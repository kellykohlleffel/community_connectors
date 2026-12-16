{#- Comment text compared as a form letter: lowercase, the connector's redaction tokens ([name], [email], [phone],
    [address]) removed so letters with different signers still match, and every run of characters that is not a
    letter or a digit turned into one space. -#}
{% macro normalized_text(column) -%}
  trim(regexp_replace(
    regexp_replace(lower({{ column }}), '\[(name|email|phone|address)\]', ' ', 'g'),
    '[^a-z0-9]+', ' ', 'g'
  ))
{%- endmacro %}

{#- True when the comment's own text only points at its attachments ("See attached file(s)"), so what the commenter
    said is in a PDF or Word file the connector does not read. -#}
{% macro is_attachment_pointer(normalized) -%}
  (length({{ normalized }}) < 200 and regexp_matches({{ normalized }}, '\battach'))
{%- endmacro %}

{#- A timestamp the connector writes with a time zone, as a UTC timestamp without one. -#}
{% macro utc(column) -%}
  timezone('UTC', {{ column }})
{%- endmacro %}
