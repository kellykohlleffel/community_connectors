-- Fails when a synced docket has no documents, or when no docket has any comment. The connector writes every docket's
-- row and documents before any comments, so a docket without documents is one the sync has not reached yet. A docket
-- with documents and no comments can be ordinary (a comment period not yet open, comments not yet posted, or none
-- received), so it is reported through docket_coverage.comments_loaded instead of failing the build.
select docket_id, 'no documents loaded' as problem
from {{ ref('stg_regulations__dockets') }}
where docket_id not in (select docket_id from {{ ref('stg_regulations__documents') }})

union all

select 'all dockets', 'no comments loaded'
where not exists (select 1 from {{ ref('stg_regulations__comments') }})
