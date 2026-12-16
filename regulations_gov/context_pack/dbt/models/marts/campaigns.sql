-- One row per mass mail campaign entry the agency posted. The agency posts one example of the letter and records how
-- many identical copies it received in submissions.
select
  comment_id,
  docket_id,
  document_id,
  submitter_organization as sponsor_organization,
  title,
  submissions,
  has_inline_text,
  attachment_count,
  posted_at,
  comment_url
from {{ ref('comments') }}
where is_mass_campaign
