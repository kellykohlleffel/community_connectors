-- One row per document, with the comments posted on it. fr_doc_num is the Federal Register document number, present
-- on proposed and final rules.
with documents as (
  select * from {{ ref('stg_regulations__documents') }}
),

comment_totals as (
  select
    document_id,
    count(*) as comment_count,
    cast(sum(submissions) as bigint) as submission_count
  from {{ ref('comments') }}
  group by document_id
)

select
  d.document_id,
  d.docket_id,
  d.document_type,
  d.subtype,
  d.title,
  d.fr_doc_num,
  d.posted_at,
  d.comment_start_at,
  d.comment_end_at,
  d.open_for_comment,
  d.is_withdrawn,
  coalesce(t.comment_count, 0) as comment_count,
  coalesce(t.submission_count, 0) as submission_count,
  'https://www.regulations.gov/document/' || d.document_id as document_url
from documents as d
left join comment_totals as t
  on d.document_id = t.document_id
