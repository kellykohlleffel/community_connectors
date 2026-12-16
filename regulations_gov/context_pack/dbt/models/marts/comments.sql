-- One row per public comment, with the document it comments on and the form letter its text belongs to.
with comments as (
  select * from {{ ref('stg_regulations__comments') }}
),

documents as (
  select document_id, document_type, fr_doc_num from {{ ref('stg_regulations__documents') }}
),

letters as (
  -- One normalized text submitted often enough, at enough length, to count as a form letter (dbt_project.yml vars)
  select normalized_text, md5(normalized_text) as form_letter_id
  from comments
  where has_inline_text and length(normalized_text) >= {{ var('form_letter_min_chars') }}
  group by normalized_text
  having count(*) >= {{ var('form_letter_min_comments') }}
)

select
  c.comment_id,
  c.docket_id,
  c.document_id,
  d.document_type,
  d.fr_doc_num,
  c.submitter_type,
  c.submitter_organization,
  c.subtype,
  c.title,
  c.comment_text,
  c.has_inline_text,
  case when c.has_inline_text then l.form_letter_id end as form_letter_id,
  c.submitter_type = 'mass_campaign' as is_mass_campaign,
  c.duplicate_comments as submissions,
  c.attachment_count,
  c.is_withdrawn,
  c.redaction_count,
  c.signature_removed,
  c.posted_at,
  cast(c.posted_at as date) as posted_day,
  c.last_modified_at,
  'https://www.regulations.gov/comment/' || c.comment_id as comment_url
from comments as c
left join documents as d
  on c.document_id = d.document_id
left join letters as l
  on c.normalized_text = l.normalized_text
