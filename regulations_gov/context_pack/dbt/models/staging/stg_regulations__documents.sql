-- One row per document. fr_doc_num is the Federal Register document number, present on rules and proposed rules.
with source as (
  select *
  from ({{ live_rows(source('regulations', 'documents')) }})
)

select
  id as document_id,
  docket_id,
  agency_id,
  document_type,
  subtype,
  title,
  fr_doc_num,
  {{ utc('posted_date') }} as posted_at,
  {{ utc('comment_start_date') }} as comment_start_at,
  {{ utc('comment_end_date') }} as comment_end_at,
  {{ utc('last_modified_date') }} as last_modified_at,
  coalesce(open_for_comment, false) as open_for_comment,
  coalesce(withdrawn, false) as is_withdrawn
from source
