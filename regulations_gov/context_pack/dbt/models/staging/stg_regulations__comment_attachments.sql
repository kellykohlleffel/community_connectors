-- One row per attachment of a comment that is still in the destination and not withdrawn. The connector stores the
-- link and never downloads the file. Rows of a deleted or withdrawn comment are left out: after a re-sync the
-- connector no longer knows which attachment rows an earlier sync wrote, so it cannot delete them when the comment
-- is withdrawn or deleted. An attachment whose comment was never loaded, or with no comment id, is kept, so the
-- relationships and not_null tests still catch it.
with source as (
  select *
  from ({{ live_rows(source('regulations', 'comment_attachments')) }})
),

kept_comments as (
  select id
  from ({{ live_rows(source('regulations', 'comments')) }})
  where not coalesce(withdrawn, false)
),

dropped_comments as (
  select id from {{ source('regulations', 'comments') }}
  except
  select id from kept_comments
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
where not exists (select 1 from dropped_comments as d where d.id = source.comment_id)
