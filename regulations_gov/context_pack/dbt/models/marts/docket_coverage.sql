-- One row per docket the connector has synced: what the pack has loaded so far, so an answer can say which
-- comments it covers.
with dockets as (
  select * from {{ ref('stg_regulations__dockets') }}
),

comment_totals as (
  select
    docket_id,
    count(*) as comments_loaded,
    cast(sum(submissions) as bigint) as submissions_loaded,
    min(posted_at) as first_posted_at,
    max(posted_at) as last_posted_at,
    max(last_modified_at) as last_modified_at
  from {{ ref('comments') }}
  group by docket_id
),

document_totals as (
  select docket_id, count(*) as documents_loaded
  from {{ ref('stg_regulations__documents') }}
  group by docket_id
)

select
  k.docket_id,
  k.agency_id,
  k.title,
  k.rin,
  coalesce(d.documents_loaded, 0) as documents_loaded,
  coalesce(c.comments_loaded, 0) as comments_loaded,
  coalesce(c.submissions_loaded, 0) as submissions_loaded,
  c.first_posted_at,
  c.last_posted_at,
  c.last_modified_at,
  'https://www.regulations.gov/docket/' || k.docket_id as docket_url
from dockets as k
left join document_totals as d
  on k.docket_id = d.docket_id
left join comment_totals as c
  on k.docket_id = c.docket_id
