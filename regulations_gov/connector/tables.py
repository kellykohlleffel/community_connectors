"""Tables of the Regulations.gov connector and the builders that turn API records into rows.

Every builder copies an explicit list of fields. A field the API adds later, or a personal field such as a
submitter's name, address, email or phone, is never written because no builder names it.
"""

# For checking that a date field holds a time the destination can store
from datetime import datetime, timezone

# For serializing the docket keywords and an attachment's file formats as JSON text
import json

# Submitter parsing and text redaction, applied before a comment row exists
import redact

# Destination table names, used by schema() and by every upsert
DOCKETS_TABLE = "dockets"
DOCUMENTS_TABLE = "documents"
COMMENTS_TABLE = "comments"
COMMENT_ATTACHMENTS_TABLE = "comment_attachments"

TABLE_CONFIG = {
    DOCKETS_TABLE: {
        "primary_key": ["id"],
        "columns": {
            "id": "STRING",
            "agency_id": "STRING",
            "docket_type": "STRING",
            "title": "STRING",
            "short_title": "STRING",
            "abstract": "STRING",
            "rin": "STRING",
            "program": "STRING",
            "category": "STRING",
            "keywords": "STRING",
            "effective_date": "UTC_DATETIME",
            "modify_date": "UTC_DATETIME",
            "object_id": "STRING",
        },
    },
    DOCUMENTS_TABLE: {
        "primary_key": ["id"],
        "columns": {
            "id": "STRING",
            "docket_id": "STRING",
            "agency_id": "STRING",
            "document_type": "STRING",
            "subtype": "STRING",
            "title": "STRING",
            "fr_doc_num": "STRING",
            "posted_date": "UTC_DATETIME",
            "comment_start_date": "UTC_DATETIME",
            "comment_end_date": "UTC_DATETIME",
            "last_modified_date": "UTC_DATETIME",
            "open_for_comment": "BOOLEAN",
            "within_comment_period": "BOOLEAN",
            "allow_late_comments": "BOOLEAN",
            "withdrawn": "BOOLEAN",
            "object_id": "STRING",
        },
    },
    COMMENTS_TABLE: {
        "primary_key": ["id"],
        "columns": {
            "id": "STRING",
            "docket_id": "STRING",
            "agency_id": "STRING",
            "comment_on_document_id": "STRING",
            "document_type": "STRING",
            "subtype": "STRING",
            "title": "STRING",
            "submitter_type": "STRING",
            "submitter_organization": "STRING",
            "gov_agency": "STRING",
            "gov_agency_type": "STRING",
            "category": "STRING",
            "comment_text": "STRING",
            "signature_removed": "BOOLEAN",
            "redaction_count": "INT",
            "duplicate_comments": "INT",
            "page_count": "INT",
            "attachment_count": "INT",
            "withdrawn": "BOOLEAN",
            "reason_withdrawn": "STRING",
            "posted_date": "UTC_DATETIME",
            "receive_date": "UTC_DATETIME",
            "postmark_date": "UTC_DATETIME",
            "last_modified_date": "UTC_DATETIME",
            "object_id": "STRING",
        },
    },
    COMMENT_ATTACHMENTS_TABLE: {
        "primary_key": ["comment_id", "attachment_id"],
        "columns": {
            "comment_id": "STRING",
            "attachment_id": "STRING",
            "title": "STRING",
            "doc_order": "INT",
            "formats": "STRING",
            "file_url": "STRING",
            "size_bytes": "LONG",
            "file_formats": "STRING",
            "redaction_count": "INT",
            "modify_date": "UTC_DATETIME",
        },
    },
}


class RecordLayoutError(RuntimeError):
    """A record lacks a field every row of its table needs."""


def as_str(value):
    """
    Keep a value only when it is non-empty text.

    Args:
        value: an API field value

    Returns:
        The stripped text, or None for anything else
    """
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def as_int(value):
    """
    Keep a value only when it is a whole number. A boolean is not a number here.

    Args:
        value: an API field value

    Returns:
        The integer, or None
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def as_bool(value):
    """
    Keep a value only when it is a boolean.

    Args:
        value: an API field value

    Returns:
        The boolean, or None
    """
    return value if isinstance(value, bool) else None


def is_utc_time(value) -> bool:
    """
    Check that a value is a time with a UTC offset in a form the SDK writes to a UTC_DATETIME column: date, "T" or a
    space, hours, minutes and seconds, optional fractional seconds, and an offset or Z, such as 2024-03-01T15:00:00Z.
    The check reads the value the way the SDK does and converts it to UTC, which fails for a time outside years 1 to
    9999 in UTC, as the SDK's conversion does.

    Args:
        value: a row value

    Returns:
        True when the SDK can write the value
    """
    if not isinstance(value, str):
        return False
    text = value.strip().replace(" ", "T", 1)
    time_format = "%Y-%m-%dT%H:%M:%S.%f%z" if "." in text else "%Y-%m-%dT%H:%M:%S%z"
    try:
        datetime.strptime(text, time_format).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return False
    return True


# Time columns a row is not written without: the comment's posting time orders and dates every comment
REQUIRED_TIMES = {"comments": ("posted_date",)}


def missing_required_time(table: str, row: dict):
    """
    Find a required time (REQUIRED_TIMES) that a row lacks or that is not a time.

    Args:
        table: the destination table
        row: the row

    Returns:
        The column's name, or None when every required time is valid
    """
    for column in REQUIRED_TIMES.get(table, ()):
        if not is_utc_time(row.get(column)):
            return column
    return None


def clear_bad_times(table: str, row: dict) -> int:
    """
    Store null in place of any UTC_DATETIME value that is not a time, so one malformed field cannot stop the sync.

    Args:
        table: the destination table
        row: the row, changed in place

    Returns:
        How many values were cleared
    """
    cleared = 0
    for column, column_type in TABLE_CONFIG[table]["columns"].items():
        value = row.get(column)
        if column_type == "UTC_DATETIME" and value is not None and not is_utc_time(value):
            row[column] = None
            cleared += 1
    return cleared


def attributes_of(record: dict) -> dict:
    """
    Read a record's attributes object.

    Args:
        record: a data object from the API

    Returns:
        The attributes, or an empty dictionary when the API sent null
    """
    attributes = record.get("attributes")
    return attributes if isinstance(attributes, dict) else {}


def build_docket_row(record: dict) -> dict:
    """
    Build a dockets row.

    Args:
        record: the docket's data object

    Returns:
        The row
    """
    attributes = attributes_of(record)
    keywords = attributes.get("keywords")
    keywords = [k for k in keywords if isinstance(k, str)] if isinstance(keywords, list) else []
    return {
        "id": record["id"],
        "agency_id": as_str(attributes.get("agencyId")),
        "docket_type": as_str(attributes.get("docketType")),
        "title": as_str(attributes.get("title")),
        "short_title": as_str(attributes.get("shortTitle")),
        "abstract": as_str(attributes.get("dkAbstract")),
        "rin": as_str(attributes.get("rin")),
        "program": as_str(attributes.get("program")),
        "category": as_str(attributes.get("category")),
        "keywords": json.dumps(keywords) if keywords else None,
        "effective_date": as_str(attributes.get("effectiveDate")),
        "modify_date": as_str(attributes.get("modifyDate")),
        "object_id": as_str(attributes.get("objectId")),
    }


def build_document_row(record: dict, docket_id: str) -> dict:
    """
    Build a documents row.

    Args:
        record: a document's data object from the list
        docket_id: the docket the list was read for

    Returns:
        The row
    """
    attributes = attributes_of(record)
    return {
        "id": record["id"],
        "docket_id": as_str(attributes.get("docketId")) or docket_id,
        "agency_id": as_str(attributes.get("agencyId")),
        "document_type": as_str(attributes.get("documentType")),
        "subtype": as_str(attributes.get("subtype")),
        "title": as_str(attributes.get("title")),
        "fr_doc_num": as_str(attributes.get("frDocNum")),
        "posted_date": as_str(attributes.get("postedDate")),
        "comment_start_date": as_str(attributes.get("commentStartDate")),
        "comment_end_date": as_str(attributes.get("commentEndDate")),
        "last_modified_date": as_str(attributes.get("lastModifiedDate")),
        "open_for_comment": as_bool(attributes.get("openForComment")),
        "within_comment_period": as_bool(attributes.get("withinCommentPeriod")),
        "allow_late_comments": as_bool(attributes.get("allowLateComments")),
        "withdrawn": as_bool(attributes.get("withdrawn")),
        "object_id": as_str(attributes.get("objectId")),
    }


def build_comment_rows(listed: dict, detail: dict, attachments: list, docket_id: str):
    """
    Build the comments row and its comment_attachments rows, with personal data removed.

    The submitter's name, read from the title and the detail's firstName and lastName, is used to remove it from
    the comment text and attachment titles and is not part of any row. A withdrawn comment keeps its row with its text cleared.

    Args:
        listed: the comment's data object from the list, which carries lastModifiedDate
        detail: the comment's data object from the detail endpoint
        attachments: the attachment objects the detail response included
        docket_id: the docket the list was read for

    Returns:
        (comment_row, attachment_rows)

    Raises:
        RecordLayoutError: if the list record has no lastModifiedDate, which the cursor needs
    """
    listed_attributes = attributes_of(listed)
    attributes = attributes_of(detail)
    last_modified = as_str(listed_attributes.get("lastModifiedDate"))
    if last_modified is None:
        raise RecordLayoutError(f"comment {listed['id']} is listed without lastModifiedDate")

    # The detail's own name fields, which an agency can fill in for a comment whose title names no one. They are
    # removed from the text too, and they tell a person named "of" an organization from the organization's own name.
    detail_name = " ".join(
        part
        for part in (as_str(attributes.get("firstName")), as_str(attributes.get("lastName")))
        if part
    )
    people = [detail_name] if detail_name else []
    submitter = redact.parse_title(
        as_str(attributes.get("title")) or as_str(listed_attributes.get("title")), people
    )
    names = redact.name_parts(submitter["submitter_name"]) + redact.name_parts(detail_name)
    organization = submitter["submitter_organization"]
    submitter_type = submitter["submitter_type"]
    # The organization field is kept only when it names an organization; a person's name in it is dropped
    organization_field = redact.organization_part(
        as_str(attributes.get("organization")) or "", people
    )
    # A person named in the organization field ("Name of the Example Board", or only a name) is removed from the
    # text too
    names = redact.name_parts(
        names + redact.people_in_field(as_str(attributes.get("organization")) or "", people)
    )
    if organization is None and organization_field is not None:
        organization = organization_field
        if submitter_type in (redact.SUBMITTER_INDIVIDUAL, redact.SUBMITTER_OTHER):
            submitter_type = redact.SUBMITTER_ORGANIZATION

    # The list record carries the posting time too, which stands in when the detail's is missing or malformed
    posted_date = as_str(attributes.get("postedDate"))
    if not is_utc_time(posted_date) and is_utc_time(listed_attributes.get("postedDate")):
        posted_date = listed_attributes["postedDate"].strip()

    withdrawn = as_bool(attributes.get("withdrawn"))
    if withdrawn is None:
        withdrawn = as_bool(listed_attributes.get("withdrawn"))
    if withdrawn:
        text = {"comment_text": None, "signature_removed": False, "redaction_count": 0}
    else:
        text = redact.redact_comment_text(attributes.get("comment"), names)
    reason_withdrawn, reason_count = redact.redact_free_text(
        attributes.get("reasonWithdrawn"), names
    )

    # An organization or title taken from the API's fields can carry a phone number, email or address too
    organization, organization_count = redact.redact_free_text(organization)
    # The commenter's names are removed from the title too, for a name the title's shape did not mark
    title, title_count = redact.redact_free_text(submitter["title"], names)

    redaction_count = text["redaction_count"] + reason_count + organization_count + title_count

    attachment_rows = []
    if not withdrawn:
        for attachment in attachments:
            attachment_rows.append(build_attachment_row(listed["id"], attachment, names))

    comment_row = {
        "id": listed["id"],
        "docket_id": as_str(attributes.get("docketId")) or docket_id,
        "agency_id": as_str(attributes.get("agencyId")),
        "comment_on_document_id": as_str(attributes.get("commentOnDocumentId")),
        "document_type": as_str(attributes.get("documentType")),
        "subtype": as_str(attributes.get("subtype")),
        "title": title,
        "submitter_type": submitter_type,
        "submitter_organization": organization,
        "gov_agency": as_str(attributes.get("govAgency")),
        "gov_agency_type": as_str(attributes.get("govAgencyType")),
        "category": as_str(attributes.get("category")),
        "comment_text": text["comment_text"],
        "signature_removed": text["signature_removed"],
        "redaction_count": redaction_count,
        "duplicate_comments": as_int(attributes.get("duplicateComments")),
        "page_count": as_int(attributes.get("pageCount")),
        "attachment_count": len(attachment_rows),
        "withdrawn": bool(withdrawn),
        "reason_withdrawn": reason_withdrawn,
        "posted_date": posted_date,
        "receive_date": as_str(attributes.get("receiveDate")),
        "postmark_date": as_str(attributes.get("postmarkDate")),
        "last_modified_date": last_modified,
        "object_id": as_str(attributes.get("objectId")),
    }
    return comment_row, attachment_rows


def build_attachment_row(comment_id: str, attachment: dict, submitter_name) -> dict:
    """
    Build a comment_attachments row: the file's metadata and link. The file itself is never fetched.

    Args:
        comment_id: the comment the attachment belongs to
        attachment: an attachment object from the detail response
        submitter_name: the names read for the comment, removed from the attachment title

    Returns:
        The row
    """
    attributes = attributes_of(attachment)
    title, count = redact.redact_free_text(attributes.get("title"), submitter_name)
    formats = []
    file_formats = attributes.get("fileFormats")
    for entry in file_formats if isinstance(file_formats, list) else []:
        if not isinstance(entry, dict):
            continue
        formats.append(
            {
                "format": as_str(entry.get("format")),
                "file_url": as_str(entry.get("fileUrl")),
                "size_bytes": as_int(entry.get("size")),
            }
        )
    first = formats[0] if formats else {}
    return {
        "comment_id": comment_id,
        "attachment_id": attachment["id"],
        "title": title,
        "doc_order": as_int(attributes.get("docOrder")),
        "formats": ",".join(f["format"] for f in formats if f["format"]) or None,
        "file_url": first.get("file_url"),
        "size_bytes": first.get("size_bytes"),
        "file_formats": json.dumps(formats) if formats else None,
        "redaction_count": count,
        "modify_date": as_str(attributes.get("modifyDate")),
    }
