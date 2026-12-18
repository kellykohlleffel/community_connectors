"""HTTP client for the Regulations.gov v4 API (https://api.regulations.gov/v4).

The API is served through api.data.gov, which counts requests per key per hour and returns the count left in the
X-RateLimit-Remaining header. The client stops before the count runs out, and on HTTP 429, by raising
RateLimitReachedError, so the connector can save its progress and end the sync instead of waiting out the hour.

List endpoints return at most 250 records a page and at most 20 pages for one query. The list date filter takes
US Eastern clock time in the form yyyy-MM-dd HH:mm:ss, while every date in a response is UTC, so a UTC cursor is
converted with the America/New_York time zone rules for that date.
"""

# For pacing requests and waiting between retries
import time

# For the UTC cursor and the overlap subtracted from it
from datetime import datetime, timedelta, timezone

# For the time zone rules of the Eastern clock time the date filter takes
from zoneinfo import ZoneInfo

# For checking ids before they go into a URL path
import re

# For encoding ids into the URL path
from urllib.parse import quote

# For making HTTP requests to external APIs
import requests

# For enabling Logs in your connector code
from fivetran_connector_sdk import Logging as log

__BASE_URL = "https://api.regulations.gov/v4"
__API_TIMEOUT_SECONDS = 60
__USER_AGENT = "Fivetran-Regulations-Gov-Connector/1.0"
__ACCEPT = "application/vnd.api+json"

__MAX_RETRIES = 4
__BASE_DELAY_SECONDS = 2
__RATE_LIMIT_STATUS = 429
__RETRYABLE_STATUS_CODES = [500, 502, 503, 504]
# Request errors worth another attempt: no connection, no answer in time, or a connection dropped while the
# body was being read
__RETRYABLE_REQUEST_ERRORS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError,
)
# Requests kept in hand when the hourly count is nearly used, so the API never has to refuse one
__RATE_LIMIT_RESERVE = 5
# The least time between two requests. The hourly limit, not this delay, bounds a sync; the delay keeps bursts
# polite.
__REQUEST_DELAY_SECONDS = 0.25

# Paging limits of the list endpoints
PAGE_SIZE = 250
MAX_PAGES_PER_QUERY = 20

# The time zone of the list date filter, and its format
__FILTER_TIME_ZONE = ZoneInfo("America/New_York")
__FILTER_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
__API_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# How far before the cursor a list starts. One second covers the filter's whole-second precision. In the hour a
# clock is set back, one Eastern clock time names two UTC times, so the list starts an hour earlier there and the
# ids already written are skipped.
__CURSOR_OVERLAP = timedelta(seconds=1)
__AMBIGUOUS_HOUR_OVERLAP = timedelta(hours=1)

# Docket and comment ids: an agency code, then hyphen-separated letters and digits, such as EPA-HQ-OW-2022-0114 and
# EPA-HQ-OW-2022-0114-1674
ID_PATTERN = re.compile(r"[A-Z][A-Z0-9]{1,19}(?:-[A-Za-z0-9]{1,20}){1,8}\Z")
__MAX_ID_LENGTH = 100
# No id is left unencoded in a URL path
__PATH_SAFE_CHARACTERS = ""


class RegulationsApiError(RuntimeError):
    """The API returned something the connector cannot use, so the sync fails instead of losing data."""

    # The HTTP status the API answered with, or None when the failure was not an HTTP status
    status_code = None


class RegulationsNotFoundError(RegulationsApiError):
    """The API answered HTTP 404: the docket or comment in the path is not on Regulations.gov."""


class RateLimitReachedError(RegulationsApiError):
    """The key's hourly request count is used up, or the API answered HTTP 429."""


def create_session(api_key: str):
    """
    Create the requests session every call of a sync shares. The key travels only in the X-Api-Key header.

    Args:
        api_key: an api.data.gov key

    Returns:
        requests.Session with the key, Accept and User-Agent headers set
    """
    session = requests.Session()
    session.headers.update({"X-Api-Key": api_key, "Accept": __ACCEPT, "User-Agent": __USER_AGENT})
    return session


class RegulationsClient:
    """A requests session plus the pacing and request counts shared by every request of one sync."""

    def __init__(self, api_key: str):
        """
        Open the session.

        Args:
            api_key: an api.data.gov key
        """
        self.request_count = 0
        self.last_request_at = None
        # The X-RateLimit-Remaining value of the last response, or None before the first response
        self.remaining = None
        self.session = create_session(api_key)

    def close(self):
        """Close the session."""
        self.session.close()


def check_id(value: str, label: str) -> str:
    """
    Check a docket or comment id before it goes into a URL path.

    Args:
        value: the id
        label: what the id is, for the error message

    Returns:
        The id

    Raises:
        RegulationsApiError: if the id is not shaped like a Regulations.gov id
    """
    if not isinstance(value, str) or len(value) > __MAX_ID_LENGTH or not ID_PATTERN.match(value):
        raise RegulationsApiError(f"{label} is not a Regulations.gov id")
    return value


def parse_api_time(value):
    """
    Read a UTC time as the API writes it.

    Args:
        value: such as 2023-06-15T00:41:38Z

    Returns:
        A timezone-aware UTC datetime, or None when the value is missing or in another form
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, __API_TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def filter_time(cursor: datetime) -> str:
    """
    Build the lower bound of a list date filter from a UTC cursor.

    Args:
        cursor: a timezone-aware UTC datetime

    Returns:
        Eastern clock time in the filter's form, a second before the cursor, or an hour and a second before it when
        that clock time falls in the repeated hour of a fall-back night
    """
    start = (cursor - __CURSOR_OVERLAP).astimezone(__FILTER_TIME_ZONE)
    # The same wall-clock time an hour apart in UTC means the clock was set back between them
    other_fold = start.replace(fold=1 - start.fold)
    if other_fold.utcoffset() != start.utcoffset():
        start = (cursor - __CURSOR_OVERLAP - __AMBIGUOUS_HOUR_OVERLAP).astimezone(
            __FILTER_TIME_ZONE
        )
    return start.strftime(__FILTER_TIME_FORMAT)


def wait_for_turn(client: RegulationsClient):
    """
    Sleep until the request delay has passed since the previous request.

    Args:
        client: the client whose last request time to read and update
    """
    if client.last_request_at is not None:
        remaining = __REQUEST_DELAY_SECONDS - (time.monotonic() - client.last_request_at)
        if remaining > 0:
            time.sleep(remaining)
    client.last_request_at = time.monotonic()


def read_remaining(response):
    """
    Read the requests left this hour from a response.

    Args:
        response: the response

    Returns:
        The X-RateLimit-Remaining value as a whole number, or None when the header is missing or not a number
    """
    headers = getattr(response, "headers", None) or {}
    value = headers.get("X-RateLimit-Remaining")
    if value is None:
        return None
    text = str(value).strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else None


def get_json_with_retry(client: RegulationsClient, path: str, params: dict, label: str) -> dict:
    """
    GET an API path with pacing and exponential backoff, and decode the JSON object in the body.

    Args:
        client: the paced session
        path: the path under the API base URL, with every id already checked and encoded
        params: query parameters
        label: what is being fetched, for log and error messages; never a response body or the key

    Returns:
        The decoded JSON object

    Raises:
        RateLimitReachedError: when the hourly count is nearly used up, or on HTTP 429
        RegulationsNotFoundError: on HTTP 404 with the API's JSON:API error document
        RegulationsApiError: if every attempt fails, the status is not 200, or the body is not a JSON object
    """
    if client.remaining is not None and client.remaining <= __RATE_LIMIT_RESERVE:
        raise RateLimitReachedError(
            f"{label}: {client.remaining} request(s) left this hour on the API key"
        )
    for attempt in range(__MAX_RETRIES):
        is_last_attempt = attempt == __MAX_RETRIES - 1
        wait_for_turn(client)
        client.request_count += 1
        try:
            response = client.session.get(
                f"{__BASE_URL}{path}",
                params=params,
                timeout=__API_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
        except __RETRYABLE_REQUEST_ERRORS as e:
            if is_last_attempt:
                raise RegulationsApiError(
                    f"{label}: {type(e).__name__} after {__MAX_RETRIES} attempts"
                ) from e
            wait_seconds = __BASE_DELAY_SECONDS * (2**attempt)
            log.warning(f"{label}: {type(e).__name__}, retrying in {wait_seconds}s")
            time.sleep(wait_seconds)
            continue
        except requests.exceptions.RequestException as e:
            raise RegulationsApiError(f"{label}: request failed ({type(e).__name__})") from e

        remaining = read_remaining(response)
        if remaining is not None:
            client.remaining = remaining
        status_code = response.status_code
        if status_code == __RATE_LIMIT_STATUS:
            # The count resets on the hour, so waiting here would hold the sync open for up to an hour
            error = RateLimitReachedError(f"{label}: HTTP 429, the API key's hourly limit")
            error.status_code = status_code
            raise error
        if status_code in __RETRYABLE_STATUS_CODES and not is_last_attempt:
            wait_seconds = __BASE_DELAY_SECONDS * (2**attempt)
            log.warning(f"{label}: HTTP {status_code}, retrying in {wait_seconds}s")
            time.sleep(wait_seconds)
            continue
        if status_code == 404 and is_error_document(response):
            error = RegulationsNotFoundError(f"{label}: HTTP 404, not on Regulations.gov")
            error.status_code = status_code
            raise error
        if status_code != 200:
            # A 404 without the API's own error document, such as a proxy's page, says nothing about the record
            error = RegulationsApiError(
                f"{label}: HTTP {status_code} after {attempt + 1} attempt(s)"
            )
            error.status_code = status_code
            raise error
        try:
            body = response.json()
        except ValueError as e:
            raise RegulationsApiError(f"{label}: the response body is not JSON") from e
        if not isinstance(body, dict):
            raise RegulationsApiError(f"{label}: the response is not a JSON object")
        return body

    raise RegulationsApiError(f"{label}: no response after {__MAX_RETRIES} attempts")


def is_error_document(response) -> bool:
    """
    Check that a response body is the API's JSON:API error document, as its 404 answers carry.

    Args:
        response: the HTTP response

    Returns:
        True when the body is a JSON object with an errors list
    """
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and isinstance(body.get("errors"), list)


def attachments_complete(record: dict, attachments: list) -> bool:
    """
    Check that the attachment objects a detail response included are every attachment its comment lists.

    Args:
        record: the comment's data object
        attachments: the attachment objects fetch_comment() kept

    Returns:
        True when the comment's relationships list its attachment ids and each one was included with its
        attributes. False when the list is missing or malformed, or an attachment it names was not usable, so the
        response cannot show that an attachment was removed.
    """
    relationships = record.get("relationships")
    linked = relationships.get("attachments") if isinstance(relationships, dict) else None
    listed = linked.get("data") if isinstance(linked, dict) else None
    if not isinstance(listed, list):
        return False
    listed_ids = set()
    for item in listed:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return False
        listed_ids.add(item["id"])
    return listed_ids <= {item["id"] for item in attachments}


def is_resource(item) -> bool:
    """
    Check the shape of one resource object in a response.

    Args:
        item: an element of data or included

    Returns:
        True when the item is an object with a text id and an attributes object
    """
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return False
    return isinstance(item.get("attributes"), dict)


def read_record(body: dict, label: str) -> dict:
    """
    Read the single resource of a detail response.

    Args:
        body: the decoded response
        label: what was fetched

    Returns:
        The data object, which has an id and an attributes object

    Raises:
        RegulationsApiError: if the data object, its id or its attributes are missing or of the wrong type
    """
    data = body.get("data")
    if not isinstance(data, dict):
        raise RegulationsApiError(f"{label}: the response has no data object")
    if not isinstance(data.get("id"), str) or not isinstance(data.get("attributes"), dict):
        raise RegulationsApiError(f"{label}: the data object has no id or attributes")
    return data


def read_list_page(body: dict, label: str):
    """
    Read one page of a list response.

    Args:
        body: the decoded response
        label: what was fetched

    Returns:
        (records, has_next_page, total) where records are the data objects, has_next_page is the API's own flag
        and total is meta.totalElements (None when it is missing)

    Raises:
        RegulationsApiError: if data is not a list, a record has no id or attributes, or hasNextPage is not a
            boolean. A list that ends early is never read as complete.
    """
    data = body.get("data")
    if not isinstance(data, list):
        raise RegulationsApiError(f"{label}: the response's data field is not a list")
    for record in data:
        if not is_resource(record):
            raise RegulationsApiError(f"{label}: a listed record has no id or attributes")
    meta = body.get("meta")
    if not isinstance(meta, dict) or not isinstance(meta.get("hasNextPage"), bool):
        raise RegulationsApiError(f"{label}: the response has no meta.hasNextPage flag")
    total = meta.get("totalElements")
    return data, meta["hasNextPage"], total if isinstance(total, int) else None


def fetch_docket(client: RegulationsClient, docket_id: str) -> dict:
    """
    Fetch one docket.

    Args:
        client: the paced session
        docket_id: a docket id

    Returns:
        The docket's data object
    """
    path = f"/dockets/{quote(check_id(docket_id, 'docket id'), safe=__PATH_SAFE_CHARACTERS)}"
    label = f"docket {docket_id}"
    return read_record(get_json_with_retry(client, path, {}, label), label)


def fetch_documents_page(client: RegulationsClient, docket_id: str, since, page_number: int):
    """
    Fetch one page of a docket's documents (rules, notices and supporting material), sorted by last change and
    then id.

    Args:
        client: the paced session
        docket_id: a docket id
        since: a UTC datetime; documents last changed from about this time on are listed. None lists every one
        page_number: from 1 to MAX_PAGES_PER_QUERY

    Returns:
        (records, has_next_page, total), as read_list_page() returns them
    """
    params = {
        "filter[docketId]": check_id(docket_id, "docket id"),
        "sort": "lastModifiedDate,documentId",
        "page[size]": PAGE_SIZE,
        "page[number]": page_number,
    }
    if since is not None:
        params["filter[lastModifiedDate][ge]"] = filter_time(since)
    label = f"documents of {docket_id}, page {page_number}"
    return read_list_page(get_json_with_retry(client, "/documents", params, label), label)


def fetch_comments_page(client: RegulationsClient, docket_id: str, since, page_number: int):
    """
    Fetch one page of a docket's comments, sorted by last change and then id.

    Args:
        client: the paced session
        docket_id: a docket id
        since: a UTC datetime; comments last changed from about this time on are listed. None lists every comment
        page_number: from 1 to MAX_PAGES_PER_QUERY

    Returns:
        (records, has_next_page, total), as read_list_page() returns them. Each record has only list fields; the
        comment text needs fetch_comment()
    """
    params = {
        "filter[docketId]": check_id(docket_id, "docket id"),
        "sort": "lastModifiedDate,documentId",
        "page[size]": PAGE_SIZE,
        "page[number]": page_number,
    }
    if since is not None:
        params["filter[lastModifiedDate][ge]"] = filter_time(since)
    label = f"comments of {docket_id}, page {page_number}"
    return read_list_page(get_json_with_retry(client, "/comments", params, label), label)


def fetch_comment(client: RegulationsClient, comment_id: str):
    """
    Fetch one comment with its attachments' metadata.

    Args:
        client: the paced session
        comment_id: a comment id from the list

    Returns:
        (record, attachments): the comment's data object, and the attachment objects the response includes, in
        the order the comment lists them
    """
    path = f"/comments/{quote(check_id(comment_id, 'comment id'), safe=__PATH_SAFE_CHARACTERS)}"
    label = f"comment {comment_id}"
    body = get_json_with_retry(client, path, {"include": "attachments"}, label)
    record = read_record(body, label)
    included = body.get("included")
    if included is None:
        return record, []
    if not isinstance(included, list):
        raise RegulationsApiError(f"{label}: the included field is not a list")
    attachments = [
        item for item in included if is_resource(item) and item.get("type") == "attachments"
    ]
    return record, attachments
