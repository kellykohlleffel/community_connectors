-- Fails when an ordinary comment stands for other than one submission, or a mass mail campaign entry for fewer than
-- one: the counts submission_count and campaign_submission_count add up. A withdrawn comment, ordinary or campaign
-- entry, may report zero, which is what the API returns for one, so it counts as no submission.
select comment_id, submitter_type, duplicate_comments
from {{ ref('stg_regulations__comments') }}
where not (is_withdrawn and duplicate_comments = 0)
  and (
    (submitter_type <> 'mass_campaign' and duplicate_comments <> 1)
    or (submitter_type = 'mass_campaign' and duplicate_comments < 1)
  )
