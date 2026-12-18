-- Fails when no docket is loaded (an empty warehouse, as after a reset, would otherwise replace the last good build)
-- or when a synced docket has no documents. The connector writes every docket's row and documents before any
-- comments, so a docket without documents is one the sync has not reached yet. A docket with documents and no
-- comments can be ordinary (a comment period not yet open, comments not yet posted, or none received), even when it
-- is the only docket, so it is reported through docket_coverage.comments_loaded instead of failing the build.
select docket_id, 'no documents loaded' as problem
from {{ ref('stg_regulations__dockets') }}
where docket_id not in (select docket_id from {{ ref('stg_regulations__documents') }})

union all

select 'all dockets', 'no dockets loaded'
where not exists (select 1 from {{ ref('stg_regulations__dockets') }})
