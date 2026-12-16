-- Fails when a withdrawn comment still has text or attachments: the connector drops both when the agency withdraws one.
select c.comment_id
from {{ ref('stg_regulations__comments') }} as c
where c.is_withdrawn
  and (
    c.comment_text is not null
    or exists (
      select 1 from {{ ref('stg_regulations__comment_attachments') }} as a where a.comment_id = c.comment_id
    )
  )
