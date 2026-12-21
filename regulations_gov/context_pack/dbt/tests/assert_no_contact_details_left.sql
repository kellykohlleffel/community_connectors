-- Fails when an email address or a U.S. phone number, with or without separators, is left in comment text, a comment
-- title, a submitter organization or an attachment title. The connector replaces them with [email] and [phone] before it writes a row.
{% set email = "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}" %}
{% set phone = "(^|[^0-9])\\(?[2-9][0-9]{2}\\)?[ .-]?[0-9]{3}[ .-]?[0-9]{4}([^0-9]|$)" %}
select comment_id as record_id, 'comment' as field
from {{ ref('stg_regulations__comments') }}
where regexp_matches(
    coalesce(comment_text, '') || ' ' || coalesce(title, '') || ' ' || coalesce(submitter_organization, ''),
    '{{ email }}'
  )
   or regexp_matches(
    coalesce(comment_text, '') || ' ' || coalesce(title, '') || ' ' || coalesce(submitter_organization, ''),
    '{{ phone }}'
  )

union all

select comment_attachment_key, 'attachment title'
from {{ ref('stg_regulations__comment_attachments') }}
where regexp_matches(coalesce(title, ''), '{{ email }}')
   or regexp_matches(coalesce(title, ''), '{{ phone }}')
