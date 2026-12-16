-- Fails when a comment points at a document the pack has not loaded, so documents.comment_count would miss it.
select comment_id, document_id
from {{ ref('stg_regulations__comments') }}
where document_id is not null
  and document_id not in (select document_id from {{ ref('stg_regulations__documents') }})
