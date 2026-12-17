-- Fails when a synced docket has no documents, when a docket with a document that was open for comment has no
-- comments, or when no docket has any comment. The connector writes every docket's row and documents before any
-- comments, so these are dockets the sync has not reached yet, and answers would treat them as dockets nobody
-- commented on.
select docket_id, 'no documents loaded' as problem
from {{ ref('stg_regulations__dockets') }}
where docket_id not in (select docket_id from {{ ref('stg_regulations__documents') }})

union all

select docket_id, 'no comments loaded on a docket that took comments'
from {{ ref('stg_regulations__documents') }}
where comment_start_at is not null
  and docket_id not in (select docket_id from {{ ref('stg_regulations__comments') }})
group by docket_id

union all

select 'all dockets', 'no comments loaded'
where not exists (select 1 from {{ ref('stg_regulations__comments') }})
