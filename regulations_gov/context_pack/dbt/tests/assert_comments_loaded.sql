-- Fails when a configured docket has no documents, or when no docket has any comment: a sync that has not reached a
-- docket yet, so answers would treat it as a docket nobody commented on.
select docket_id, 'no documents loaded' as problem
from {{ ref('stg_regulations__dockets') }}
where docket_id not in (select docket_id from {{ ref('stg_regulations__documents') }})

union all

select 'all dockets', 'no comments loaded'
where not exists (select 1 from {{ ref('stg_regulations__comments') }})
