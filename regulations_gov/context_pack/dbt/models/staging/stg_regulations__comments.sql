-- One row per public comment. normalized_text is what form letters are matched on; has_inline_text is false when the
-- comment's text is empty or only points at its attached files, and for a withdrawn comment, whose text the connector
-- drops.
with source as (
  select *
  from ({{ live_rows(source('regulations', 'comments')) }})
),

normalized as (
  select
    *,
    {{ normalized_text('comment_text') }} as normalized_text
  from source
)

select
  id as comment_id,
  docket_id,
  agency_id,
  comment_on_document_id as document_id,
  subtype,
  title,
  submitter_type,
  submitter_organization,
  gov_agency,
  gov_agency_type,
  category,
  comment_text,
  normalized_text,
  coalesce(
    not coalesce(withdrawn, false)
    and coalesce(normalized_text, '') <> ''
    and not {{ is_attachment_pointer('normalized_text', 'attachment_count') }},
    false
  ) as has_inline_text,
  coalesce(signature_removed, false) as signature_removed,
  coalesce(redaction_count, 0) as redaction_count,
  duplicate_comments,
  page_count,
  coalesce(attachment_count, 0) as attachment_count,
  coalesce(withdrawn, false) as is_withdrawn,
  reason_withdrawn,
  {{ utc('posted_date') }} as posted_at,
  {{ utc('receive_date') }} as received_at,
  {{ utc('last_modified_date') }} as last_modified_at
from normalized
