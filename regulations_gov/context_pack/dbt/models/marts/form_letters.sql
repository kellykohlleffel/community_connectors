-- One row per form letter: an identical inline comment text that commenters posted as separate comments, which the
-- agency did not group into a mass mail campaign entry.
with letters as (
  select *
  from {{ ref('comments') }}
  where form_letter_id is not null
),

ranked as (
  select
    *,
    row_number() over (partition by form_letter_id order by posted_at, comment_id) as letter_rank
  from letters
)

select
  form_letter_id,
  min(docket_id) as docket_id,
  count(*) as comment_count,
  count(distinct docket_id) as docket_count,
  min(posted_at) as first_posted_at,
  max(posted_at) as last_posted_at,
  max(case when letter_rank = 1 then comment_id end) as first_comment_id,
  max(case when letter_rank = 1 then left(comment_text, 400) end) as text_excerpt,
  cast(max(length(comment_text)) as integer) as text_length
from ranked
group by form_letter_id
