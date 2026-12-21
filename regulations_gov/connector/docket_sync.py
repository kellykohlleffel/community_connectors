"""The reads of one docket: the docket itself, its documents, and its comments.

Documents and comments are read incrementally. The saved cursor of each list is the lastModifiedDate of the last
record written (UTC) and the ids written at that exact time. The lists are sorted by lastModifiedDate and then id,
and every query starts from the newest time already seen, so a list longer than the API's page cap is read through
a series of queries, and a sync stopped inside a group of records that share one time resumes inside that group.

The API sometimes gives a lastModifiedDate later than the time the record is read. The saved cursor never passes
the time the sync started, so a record posted or changed in between, with a correct date, is still read by the next
sync. Records dated after the start are written each time and read again by later syncs until that time passes.

The attachment ids last written for each comment are kept in the state too, so an attachment the comment no longer
lists, or every attachment of a comment that was withdrawn, is deleted when the comment is written again.
"""

# For the time a sync started, which caps the saved cursors
from datetime import datetime, timezone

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
    clear_bad_times,
    missing_required_time,
)

# State keys: the comment cursors and the document cursors (one entry per docket), the attachment ids written for
# each comment, and the docket the next sync reads comments from first
COMMENTS_STATE = "comments"
DOCUMENTS_STATE = "documents"
ATTACHMENTS_STATE = "attachments"
NEXT_COMMENT_DOCKET_STATE = "next_comment_docket"
# Keys of one list cursor
CURSOR_TIME_KEY = "last_modified_date"
CURSOR_IDS_KEY = "ids_at_last_modified_date"
# Records written between two checkpoints
__RECORDS_PER_CHECKPOINT = 50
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
        # No saved cursor passes this time (UTC, whole seconds, as the API gives times)
        self.started = datetime.now(timezone.utc).replace(microsecond=0)
        self.detail_calls = 0
        self.rows_written = {}
        # Comments the list named and the detail endpoint then reported as not found, since the last checkpoint
        self.comments_not_found = 0
        # Date values stored as null because they were not times, since the last checkpoint
        self.bad_times = 0
        # Comments skipped because their posting time was missing or not a time, since the last checkpoint
        self.comments_without_posted_date = 0
        # Of those, the withdrawn comments whose rows were cleared and deleted
        self.withdrawn_comments_deleted = 0
        # Comments whose detail response did not include every attachment it lists, so no attachment row of theirs
        # was deleted, since the last checkpoint
        self.attachments_unconfirmed = 0
        # Records dated later than the time they were read, since the last checkpoint
        self.future_dated = 0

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


def prepare_state(state: dict):
    """
    Make sure the state holds the dictionaries the sync writes into, in place. The state is empty on the first sync.

    Args:
        state: the state from the previous sync
    """
    for key in (COMMENTS_STATE, DOCUMENTS_STATE, ATTACHMENTS_STATE):
        if not isinstance(state.get(key), dict):
            state[key] = {}


def list_cursor(state: dict, state_key: str, docket_id: str):
    """
    Read a docket's saved cursor for one list.

    Args:
        state: the sync state
        state_key: COMMENTS_STATE or DOCUMENTS_STATE
        docket_id: the docket

    Returns:
        (cursor_time, ids): the UTC time of the last record written, or None before the first one, and the ids
        written at exactly that time
    """
    saved = state[state_key].get(docket_id)
    if not isinstance(saved, dict):
        return None, set()
    cursor_time = api.parse_api_time(saved.get(CURSOR_TIME_KEY))
    ids = saved.get(CURSOR_IDS_KEY)
    if cursor_time is None or not isinstance(ids, list):
        return None, set()
    return cursor_time, {value for value in ids if isinstance(value, str)}


def save_cursor(state: dict, state_key: str, docket_id: str, cursor_time, ids: set):
    """
    Write a docket's cursor for one list into the state, in place.

    Args:
        state: the sync state
        state_key: COMMENTS_STATE or DOCUMENTS_STATE
        docket_id: the docket
        cursor_time: the UTC time of the last record written
        ids: the ids written at exactly that time
    """
    state[state_key][docket_id] = {
        CURSOR_TIME_KEY: cursor_time.strftime(__CURSOR_TIME_FORMAT),
        CURSOR_IDS_KEY: sorted(ids),
    }


def upsert_row(table: str, row: dict, progress: SyncProgress):
    """
    Write one row, with any date value that is not a time stored as null and counted.

    Args:
        table: the destination table
        row: the row
        progress: the sync's counts
    """
    progress.bad_times += clear_bad_times(table, row)
    for key, value in row.items():
        if isinstance(value, str):
            # Valid JSON can carry a lone surrogate, which cannot be written as UTF-8; it becomes "?"
            row[key] = value.encode("utf-8", "replace").decode("utf-8")
    # The 'upsert' operation is used to insert or update data in the destination table.
    # The first argument is the name of the destination table.
    # The second argument is a dictionary containing the record to be upserted.
    op.upsert(table=table, data=row)
    progress.count(table)


def sync_docket(client, docket_id: str, progress: SyncProgress):
    """
    Write the docket's own row.

    Args:
        client: the paced session
        docket_id: the docket
        progress: the sync's counts
    """
    record = api.fetch_docket(client, docket_id)
    upsert_row(DOCKETS_TABLE, build_docket_row(record), progress)


def listed_time(record: dict, kind: str):
    """
    Read the lastModifiedDate of a listed record.

    Args:
        record: a data object from a list
        kind: "comment" or "document", for the error message

    Returns:
        The UTC datetime

    Raises:
        RecordLayoutError: if the field is missing or not in the API's time format
    """
    value = api.parse_api_time(record["attributes"].get("lastModifiedDate"))
    if value is None:
        raise RecordLayoutError(
            f"{kind} {record['id']} is listed without a usable lastModifiedDate"
        )
    return value


def written_before(record: dict, record_time, cursor_time, written_ids: set) -> bool:
    """
    Decide whether a listed record was written by this or an earlier sync.

    Args:
        record: the data object from the list
        record_time: its lastModifiedDate
        cursor_time: the cursor's time, or None before the first record
        written_ids: the ids written at exactly the cursor's time

    Returns:
        True for a record older than the cursor, or at the cursor's time and already in its ids
    """
    if cursor_time is None:
        return False
    if record_time == cursor_time:
        return record["id"] in written_ids
    return record_time < cursor_time


def sync_list(
    client,
    docket_id: str,
    state: dict,
    kind: str,
    write,
    save,
    progress: SyncProgress,
    budget_left=None,
) -> bool:
    """
    Write a docket's new and changed records of one list, from the saved cursor on.

    Each query lists records changed from the newest time already seen. A page whose records all share the
    query's start time is followed by the next page of the same query; any other page starts a new query from its
    last time, so the API's page cap only limits how many records may share one time. The saved cursor is the
    earlier of the last record's time and the time the sync started.

    Args:
        client: the paced session
        docket_id: the docket
        state: the sync state, whose cursor for the docket is updated in place
        kind: "comment" or "document"
        write: called with each record to write
        save: called with no arguments to checkpoint the state
        progress: the sync's start time and counts
        budget_left: called before each record; when it returns False the list stops. None reads to the end

    Returns:
        True when the list was read to its end, False when the budget ran out first

    Raises:
        RegulationsApiError: if the list is not sorted by time, or more records share one time than one query
            returns
        RateLimitReachedError: when the API key's hourly limit is reached
    """
    state_key = COMMENTS_STATE if kind == "comment" else DOCUMENTS_STATE
    fetch_page = api.fetch_comments_page if kind == "comment" else api.fetch_documents_page
    cursor_time, written_ids = list_cursor(state, state_key, docket_id)
    if cursor_time is not None and cursor_time > progress.started:
        # A cursor saved past this sync's start would skip every record dated before it, and the records it hid
        # cannot be told apart, so the list is read again from its start
        cursor_time, written_ids = None, set()
    query_start = cursor_time
    page_number = 1
    since_checkpoint = 0
    while True:
        records, has_next_page, total = fetch_page(client, docket_id, query_start, page_number)
        page_last_time = None
        for record in records:
            record_time = listed_time(record, kind)
            if page_last_time is not None and record_time < page_last_time:
                raise api.RegulationsApiError(
                    f"{kind}s of {docket_id}: the list is not sorted by lastModifiedDate"
                )
            page_last_time = record_time
            if written_before(record, record_time, cursor_time, written_ids):
                continue
            if budget_left is not None and not budget_left():
                save()
                return False
            write(record)
            if record_time > datetime.now(timezone.utc):
                progress.future_dated += 1
            if cursor_time is None or record_time > cursor_time:
                cursor_time, written_ids = record_time, {record["id"]}
            else:
                written_ids.add(record["id"])
            if cursor_time > progress.started:
                # A later record changed with a correct date before this time must still be read
                save_cursor(state, state_key, docket_id, progress.started, set())
            else:
                save_cursor(state, state_key, docket_id, cursor_time, written_ids)
            since_checkpoint += 1
            if since_checkpoint >= __RECORDS_PER_CHECKPOINT:
                save()
                since_checkpoint = 0
        read_so_far = (page_number - 1) * api.PAGE_SIZE + len(records)
        if not has_next_page and isinstance(total, int) and read_so_far < total:
            raise api.RegulationsApiError(
                f"{kind}s of {docket_id}: page {page_number} is marked as the last, but the query counts "
                f"{total} {kind}s and {read_so_far} were listed"
            )
        if has_next_page and not records and isinstance(total, int) and read_so_far < total:
            raise api.RegulationsApiError(
                f"{kind}s of {docket_id}: page {page_number} is empty but marked as having a next page, and the "
                f"query counts {total} {kind}s while {read_so_far} were listed"
            )
        if not has_next_page or not records:
            save()
            return True
        if query_start is None or page_last_time > query_start:
            query_start, page_number = page_last_time, 1
        elif page_number >= api.MAX_PAGES_PER_QUERY:
            raise api.RegulationsApiError(
                f"{kind}s of {docket_id}: more {kind}s share one lastModifiedDate, or one Eastern clock "
                "second of a fall-back hour, than one query returns, or the API returned the same page again"
            )
        else:
            page_number += 1


def sync_documents(client, docket_id: str, state: dict, progress: SyncProgress, save):
    """
    Write the docket's new and changed documents: its rules, notices and supporting material.

    Args:
        client: the paced session
        docket_id: the docket
        state: the sync state, whose document cursor for the docket is updated in place
        progress: the sync's counts
        save: called with no arguments to checkpoint the state
    """

    def write(record):
        upsert_row(DOCUMENTS_TABLE, build_document_row(record, docket_id), progress)

    sync_list(client, docket_id, state, "document", write, save, progress)


def write_comment(
    client, record: dict, docket_id: str, state: dict, progress: SyncProgress
) -> bool:
    """
    Fetch one listed comment's detail and write it with its attachments, deleting any attachment row the comment
    no longer has.

    Args:
        client: the paced session
        record: the comment's data object from the list
        docket_id: the docket
        state: the sync state, whose attachment ids for the comment are updated in place
        progress: the sync's counts; one detail call is counted

    Returns:
        True when the comment was written, False when the API no longer finds it or the comment has no valid
        posting time
    """
    progress.detail_calls += 1
    try:
        detail, attachments = api.fetch_comment(client, record["id"])
    except api.RegulationsNotFoundError:
        log.warning(f"Comment {record['id']} was listed and then not found; skipped")
        progress.comments_not_found += 1
        return False
    comment_row, attachment_rows = build_comment_rows(record, detail, attachments, docket_id)
    missing = missing_required_time(COMMENTS_TABLE, comment_row)
    if missing is not None:
        # The comment is skipped and the cursor moves past it; it is read again when its record changes. A
        # withdrawn comment's text must not stay in the destination. A delete only marks a row deleted and keeps
        # its values, so the row is first written with its text cleared and no posting time, then deleted.
        progress.comments_without_posted_date += 1
        if comment_row["withdrawn"]:
            log.warning(f"Comment {record['id']} is withdrawn and has no valid {missing}; deleted")
            comment_row[missing] = None
            upsert_row(COMMENTS_TABLE, comment_row, progress)
            delete_comment(record["id"], state)
            progress.withdrawn_comments_deleted += 1
        else:
            log.warning(f"Comment {record['id']} has no valid {missing}; skipped")
        return False

    current = sorted({row["attachment_id"] for row in attachment_rows})
    previous = state[ATTACHMENTS_STATE].get(record["id"])
    if not comment_row["withdrawn"] and not api.attachments_complete(detail, attachments):
        # A response that does not show every attachment the comment lists cannot show that one was removed, so
        # the rows already written are kept, counted on the comment, and the next change to the comment reads
        # them again
        progress.attachments_unconfirmed += 1
        current = sorted(set(previous or []) | set(current))
        comment_row["attachment_count"] = len(current)
    upsert_row(COMMENTS_TABLE, comment_row, progress)
    for attachment_row in attachment_rows:
        upsert_row(COMMENT_ATTACHMENTS_TABLE, attachment_row, progress)
    for attachment_id in sorted(set(previous or []) - set(current)):
        # The 'delete' operation marks a row as deleted in the destination table.
        # The first argument is the name of the destination table.
        # The second argument is a dictionary containing the primary key of the row.
        op.delete(
            table=COMMENT_ATTACHMENTS_TABLE,
            keys={"comment_id": record["id"], "attachment_id": attachment_id},
        )
    if current:
        state[ATTACHMENTS_STATE][record["id"]] = current
    else:
        state[ATTACHMENTS_STATE].pop(record["id"], None)
    return True


def delete_comment(comment_id: str, state: dict):
    """
    Delete a comment's row and every attachment row written for it.

    Args:
        comment_id: the comment
        state: the sync state, whose attachment ids for the comment are removed
    """
    for attachment_id in state[ATTACHMENTS_STATE].pop(comment_id, None) or []:
        # The 'delete' operation marks a row as deleted in the destination table.
        # The first argument is the name of the destination table.
        # The second argument is a dictionary containing the primary key of the row.
        op.delete(
            table=COMMENT_ATTACHMENTS_TABLE,
            keys={"comment_id": comment_id, "attachment_id": attachment_id},
        )
    # The 'delete' operation marks a row as deleted in the destination table.
    # The first argument is the name of the destination table.
    # The second argument is a dictionary containing the primary key of the row.
    op.delete(table=COMMENTS_TABLE, keys={"id": comment_id})


def sync_comments(client, docket_id: str, state: dict, progress: SyncProgress, save) -> bool:
    """
    Write the docket's new and changed comments, from the saved cursor on, while the detail-call budget lasts.

    Args:
        client: the paced session
        docket_id: the docket
        state: the sync state, whose cursor for the docket is updated in place
        progress: the sync's budget and counts
        save: called with no arguments to checkpoint the state

    Returns:
        True when the docket's list was read to its end, False when the detail-call budget ran out first
    """

    def write(record):
        write_comment(client, record, docket_id, state, progress)

    return sync_list(
        client, docket_id, state, "comment", write, save, progress, progress.budget_left
    )
