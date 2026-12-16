-- Fails when the marts disagree with each other: form letter counts against their comments, campaign submissions
-- against comments, and docket coverage against comments.
with checks as (
  select
    'form_letters' as mart,
    (select coalesce(sum(comment_count), 0) from {{ ref('form_letters') }}) as mart_total,
    (select count(*) from {{ ref('comments') }} where form_letter_id is not null) as comment_total
  union all
  select
    'campaigns',
    (select coalesce(sum(submissions), 0) from {{ ref('campaigns') }}),
    (select coalesce(sum(submissions), 0) from {{ ref('comments') }} where is_mass_campaign)
  union all
  select
    'docket_coverage',
    (select coalesce(sum(comments_loaded), 0) from {{ ref('docket_coverage') }}),
    (select count(*) from {{ ref('comments') }})
)

select * from checks where mart_total <> comment_total
