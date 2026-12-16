"""The reads of one docket: the docket itself, its documents, and its comments.

Comments are read incrementally. The saved cursor for a docket is the lastModifiedDate of the last comment written
(UTC) and the ids written at that exact time. The list is sorted by lastModifiedDate and then id, and every query
starts from the newest time already seen, so a list longer than the API's page cap is read through a series of
queries, and a sync stopped inside a group of comments that share one time resumes inside that group.
"""

# For enabling Logs in your connector code
from fivetran_connector_sdk import Logging as log

# For supporting Data operations like upsert(), update(), delete() and checkpoint()
from fivetran_connector_sdk import Operations as op

# The paced, retrying client for the Regulations.gov API
import regulations_client as api

# Destination tables and the row builders
from tables import (
    COMMENT_ATTACHMENTS_TABLE,
    COMMENTS_TABLE,
    DOCKETS_TABLE,
    DOCUMENTS_TABLE,
    RecordLayoutError,
    build_comment_rows,
    build_docket_row,
    build_document_row,
)

# State key of the comment cursors, one entry per docket
COMMENTS_STATE = "comments"
# Keys of one docket's comment cursor
CURSOR_TIME_KEY = "last_modified_date"
CURSOR_IDS_KEY = "ids_at_last_modified_date"
# Comments written between two checkpoints
__COMMENTS_PER_CHECKPOINT = 50
__CURSOR_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class SyncProgress:
    """The detail-call budget of one sync and the counts reported on the dashboard at each checkpoint."""

    def __init__(self, max_detail_calls: int):
        """
        Start a sync's counts.

        Args:
            max_detail_calls: the most comment detail calls this sync may make
        """
        self.max_detail_calls = max_detail_calls
        self.detail_calls = 0
        self.rows_written = {}
        # Comments the list named and the detail endpoint then reported as not found, since the last checkpoint
        self.comments_not_found = 0

    def budget_left(self) -> bool:
        """
        Check the detail-call budget.

        Returns:
            True while another comment detail call is allowed
        """
        return self.detail_calls < self.max_detail_calls

    def count(self, table: str, rows: int = 1):
        """
        Count rows written to a table.

        Args:
            table: the table name
            rows: how many rows
        """
        self.rows_written[table] = self.rows_written.get(table, 0) + rows


def comment_cursor(state: dict, docket_id: str):
    """
    Read a docket's saved comment cursor.

    Args:
        state: the sync state, which holds a dictionary under COMMENTS_STATE
        docket_id: the docket

    Returns:
        (cursor_time, ids): the UTC time of the last comment written, or None before the first one, and the ids
        written at exactly that time
    """
    saved = state[COMMENTS_STATE].get(docket_id)
    if not isinstance(saved, dict):
        return None, set()
    cursor_time = api.parse_api_time(saved.get(CURSOR_TIME_KEY))
    ids = saved.get(CURSOR_IDS_KEY)
    if cursor_time is None or not isinstance(ids, list):
        return None, set()
    return cursor_time, {value for value in ids if isinstance(value, str)}


def save_cursor(state: dict, docket_id: str, cursor_time, ids: set):
    """
    Write a docket's comment cursor into the state, in place.

    Args:
        state: the sync state
        docket_id: the docket
        cursor_time: the UTC time of the last comment written
        ids: the ids written at exactly that time
    """
    state[COMMENTS_STATE][docket_id] = {
        CURSOR_TIME_KEY: cursor_time.strftime(__CURSOR_TIME_FORMAT),
        CURSOR_IDS_KEY: sorted(ids),
    }


def sync_docket(client, docket_id: str, progress: SyncProgress):
    """
    Write the docket's own row.

    Args:
        client: the paced session
        docket_id: the docket
        progress: the sync's counts
    """
    record = api.fetch_docket(client, docket_id)
    # The 'upsert' operation is used to insert or update data in the destination table.
    # The first argument is the name of the destination table.
    # The second argument is a dictionary containing the record to be upserted.
    op.upsert(table=DOCKETS_TABLE, data=build_docket_row(record))
    progress.count(DOCKETS_TABLE)


def sync_documents(client, docket_id: str, progress: SyncProgress):
    """
    Write every document of the docket: its rules, notices and supporting material. Dockets hold few documents,
    so the list is read in full on every sync.

    Args:
        client: the paced session
        docket_id: the docket
        progress: the sync's counts

    Raises:
        RegulationsApiError: if the list is longer than one query can return
    """
    page_number = 1
    while True:
        records, has_next_page, _ = api.fetch_documents_page(client, docket_id, page_number)
        for record in records:
            # The 'upsert' operation is used to insert or update data in the destination table.
            # The first argument is the name of the destination table.
            # The second argument is a dictionary containing the record to be upserted.
            op.upsert(table=DOCUMENTS_TABLE, data=build_document_row(record, docket_id))
        progress.count(DOCUMENTS_TABLE, len(records))
        if not has_next_page or not records:
            return
        if page_number >= api.MAX_PAGES_PER_QUERY:
            raise api.RegulationsApiError(
                f"documents of {docket_id}: more documents than one list query returns"
            )
        page_number += 1


def listed_time(record: dict):
    """
    Read the lastModifiedDate of a listed comment.

    Args:
        record: a comment's data object from the list

    Returns:
        The UTC datetime

    Raises:
        RecordLayoutError: if the field is missing or not in the API's time format
    """
    value = api.parse_api_time(record["attributes"].get("lastModifiedDate"))
    if value is None:
        raise RecordLayoutError(
            f"comment {record['id']} is listed without a usable lastModifiedDate"
        )
    return value


def written_before(record: dict, record_time, cursor_time, written_ids: set) -> bool:
    """
    Decide whether a listed comment was written by this or an earlier sync.

    Args:
        record: the comment's data object from the list
        record_time: its lastModifiedDate
        cursor_time: the cursor's time, or None before the first comment
        written_ids: the ids written at exactly the cursor's time

    Returns:
        True for a comment older than the cursor, or at the cursor's time and already in its ids
    """
    if cursor_time is None:
        return False
    if record_time == cursor_time:
        return record["id"] in written_ids
    return record_time < cursor_time


def write_comment(client, record: dict, docket_id: str, progress: SyncProgress) -> bool:
    """
    Fetch one listed comment's detail and write it with its attachments.

    Args:
        client: the paced session
        record: the comment's data object from the list
        docket_id: the docket
        progress: the sync's counts; one detail call is counted

    Returns:
        True when the comment was written, False when the API no longer finds it
    """
    progress.detail_calls += 1
    try:
        detail, attachments = api.fetch_comment(client, record["id"])
    except api.RegulationsNotFoundError:
        log.warning(f"Comment {record['id']} was listed and then not found; skipped")
        progress.comments_not_found += 1
        return False
    comment_row, attachment_rows = build_comment_rows(record, detail, attachments, docket_id)
    # The 'upsert' operation is used to insert or update data in the destination table.
    # The first argument is the name of the destination table.
    # The second argument is a dictionary containing the record to be upserted.
    op.upsert(table=COMMENTS_TABLE, data=comment_row)
    for attachment_row in attachment_rows:
        # The 'upsert' operation is used to insert or update data in the destination table.
        # The first argument is the name of the destination table.
        # The second argument is a dictionary containing the record to be upserted.
        op.upsert(table=COMMENT_ATTACHMENTS_TABLE, data=attachment_row)
    progress.count(COMMENTS_TABLE)
    progress.count(COMMENT_ATTACHMENTS_TABLE, len(attachment_rows))
    return True


def sync_comments(client, docket_id: str, state: dict, progress: SyncProgress, save) -> bool:
    """
    Write the docket's new and changed comments, from the saved cursor on.

    Each query lists comments changed from the newest time already seen. A page whose comments all share the
    query's start time is followed by the next page of the same query; any other page starts a new query from its
    last time, so the API's page cap only limits how many comments may share one time.

    Args:
        client: the paced session
        docket_id: the docket
        state: the sync state, whose cursor for the docket is updated in place
        progress: the sync's budget and counts
        save: called with no arguments to checkpoint the state

    Returns:
        True when the docket's list was read to its end, False when the detail-call budget ran out first

    Raises:
        RegulationsApiError: if the list is not sorted by time, or more comments share one time than one query
            returns
        RateLimitReachedError: when the API key's hourly limit is reached
    """
    cursor_time, written_ids = comment_cursor(state, docket_id)
    query_start = cursor_time
    page_number = 1
    since_checkpoint = 0
    while True:
        records, has_next_page, _ = api.fetch_comments_page(
            client, docket_id, query_start, page_number
        )
        page_last_time = None
        for record in records:
            record_time = listed_time(record)
            if page_last_time is not None and record_time < page_last_time:
                raise api.RegulationsApiError(
                    f"comments of {docket_id}: the list is not sorted by lastModifiedDate"
                )
            page_last_time = record_time
            if written_before(record, record_time, cursor_time, written_ids):
                continue
            if not progress.budget_left():
                save()
                return False
            write_comment(client, record, docket_id, progress)
            if cursor_time is None or record_time > cursor_time:
                cursor_time, written_ids = record_time, {record["id"]}
            else:
                written_ids.add(record["id"])
            save_cursor(state, docket_id, cursor_time, written_ids)
            since_checkpoint += 1
            if since_checkpoint >= __COMMENTS_PER_CHECKPOINT:
                save()
                since_checkpoint = 0
        if not has_next_page or not records:
            save()
            return True
        if query_start is None or page_last_time > query_start:
            query_start, page_number = page_last_time, 1
        elif page_number >= api.MAX_PAGES_PER_QUERY:
            raise api.RegulationsApiError(
                f"comments of {docket_id}: more comments share one lastModifiedDate than one query returns"
            )
        else:
            page_number += 1
