-- Fails when a withdrawn comment still has text: the connector drops it when the agency withdraws the comment. The
-- comment's attachment rows are left out by stg_regulations__comment_attachments, because after a re-sync the
-- connector no longer knows which ones an earlier sync wrote.
select c.comment_id
from {{ ref('stg_regulations__comments') }} as c
where c.is_withdrawn
  and c.comment_text is not null
