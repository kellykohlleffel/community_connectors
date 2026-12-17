-- One row per docket the connector has synced.
with source as (
  select *
  from ({{ live_rows(source('regulations', 'dockets')) }})
)

select
  id as docket_id,
  agency_id,
  docket_type,
  title,
  short_title,
  abstract,
  rin,
  program,
  category,
  keywords,
  {{ utc('effective_date') }} as effective_at,
  {{ utc('modify_date') }} as modified_at
from source
