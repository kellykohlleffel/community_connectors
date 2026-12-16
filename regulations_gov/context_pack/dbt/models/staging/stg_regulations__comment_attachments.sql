-- One row per attachment. The connector stores the link and never downloads the file.
with source as (
  select *
  from ({{ live_rows(source('regulations', 'comment_attachments')) }})
)

select
  comment_id || '|' || attachment_id as comment_attachment_key,
  comment_id,
  attachment_id,
  title,
  doc_order,
  formats,
  file_url,
  size_bytes,
  coalesce(redaction_count, 0) as redaction_count,
  {{ utc('modify_date') }} as modified_at
from source
