---
name: "Regulations.gov"
description: "Sync the public comments on federal rules from the Regulations.gov v4 API (dockets, documents, comment text and attachment metadata), incrementally and within the API key's hourly limit, with submitter names and contact details removed before they land, and a context pack ([regulations_gov/context_pack](https://github.com/fivetran/community_connectors/tree/main/regulations_gov/context_pack)) that gives AI agents tested dbt v2 tables on DuckDB, an Agents Schema of the project, and agent instructions with checked questions."
category: "AI and Connector SDK"
---

# Regulations.gov Connector Example

## Connector overview

This connector syncs public comments on federal rulemakings from the [Regulations.gov v4 API](https://open.gsa.gov/api/regulationsgov/), run by the U.S. General Services Administration. For each docket named in the configuration it writes the docket, the docket's documents (proposed and final rules, notices, supporting material), every comment with its text, and the title, format, size and link of each file attached to a comment.

The comment list returns no text, so a usable copy of a docket's comments takes one detail request per comment, and a standard API key allows 1,000 requests an hour. The connector makes those requests within a per-sync budget, saves its position after every batch, and on the next sync continues from where it stopped. After the first full read, each sync reads only the documents and comments that are new or changed.

Use cases include:
- Reading a docket's comments as a table instead of one page at a time in the browser.
- Measuring organized campaigns: an agency that groups identical submissions posts one entry with a count of the duplicates (`duplicate_comments`), so the real volume behind a docket is the sum of those counts.
- Joining comments to the rule they respond to. A document's `fr_doc_num` is its Federal Register document number, which the Federal Register API and its connector use as a key.

Submitter names, street addresses, email addresses and phone numbers are removed before a row is written. Refer to [Data handling](#data-handling).

## Accreditation

This example was contributed by [Kelly Kohlleffel](https://github.com/kellykohlleffel).

## Requirements

- [Supported Python versions](https://github.com/fivetran/community_connectors/blob/main/README.md#requirements)
- Operating system:
  - Windows: 10 or later (64-bit only)
  - macOS: 13 (Ventura) or later (Apple Silicon [arm64] or Intel [x86_64])
  - Linux: Distributions such as Ubuntu 20.04 or later, Debian 10 or later, or Amazon Linux 2 or later (arm64 or x86_64)

The connector was tested with Python 3.12.

## Getting started

Refer to the [Connector SDK Setup Guide](https://fivetran.com/docs/connector-sdk/getting-started) to get started.

To initialize a new Connector SDK project using this connector as a starting point, run:

```bash
fivetran init --template regulations_gov
```

`fivetran init` initializes a new Connector SDK project by setting up the project structure, configuration files, and a connector you can run immediately with `fivetran debug`. For more information on `fivetran init`, refer to the [Connector SDK `init` documentation](https://fivetran.com/docs/connector-sdk/getting-started/connector-sdk-commands#fivetraninit).

This template creates `connector/` and the optional `context_pack/` side by side. Run `fivetran debug` and `fivetran deploy` from `connector/`.

> Note: Ensure you have updated the `configuration.json` file with the necessary parameters before running `fivetran debug`. See the [Configuration file](#configuration-file) section for details on the required configuration parameters.

## Features

- Syncs `dockets`, `documents`, `comments` and `comment_attachments` for one or more dockets.
- Reads documents and comments incrementally by their last-modified time, with one detail request per new or changed comment.
- Writes every docket's own row and documents before any comments, and when the per-sync budget or the hourly limit runs out, starts the next sync's comments with the docket after the one it stopped in, so a large docket does not hold back the others.
- Deletes the attachment rows of a comment that no longer lists them, or that was withdrawn.
- Caps the detail requests of one sync (`max_detail_calls_per_sync`) and stops before the API key's hourly limit runs out, saving its position so the next sync continues.
- Converts the saved UTC cursor to the US Eastern clock time the API's date filter takes, by the time zone rules of each date.
- Removes submitter names, addresses and contact details, keeps organization names, and records a submitter type for every comment.
- Keeps attachment metadata and links only. Attachment files are not downloaded.
- Provides a setup form with one field per configuration key and a setup test that reads each configured docket.

## Configuration file

The connector requires the following configuration parameters:

```json
{
  "api_key": "<YOUR_API_DATA_GOV_KEY>",
  "docket_ids": "<COMMA_SEPARATED_DOCKET_IDS>",
  "max_detail_calls_per_sync": "<MAX_DETAIL_CALLS_PER_SYNC>"
}
```

- `api_key` (required): your api.data.gov API key. Refer to [Authentication](#authentication).
- `docket_ids` (required): comma-separated Regulations.gov docket IDs, such as `EPA-HQ-OW-2022-0114`. A docket ID is shown on the docket's page on Regulations.gov. An ID starts with the agency's code in capitals, as Regulations.gov shows it; after that, IDs that differ only in case are one docket. At most 50 per connection.
- `max_detail_calls_per_sync` (optional): the most comments one sync reads, at one request each. Defaults to 900, which leaves room under a standard key's 1,000 requests an hour for the docket, document and list requests of the same sync for up to about 30 dockets. Each docket needs at least three more requests a sync, so with more dockets lower it, or a sync can end at the hourly limit with a warning and go on at the next sync. Raise it only if api.data.gov has raised your key's limit.

> Note: Ensure that the `configuration.json` file is not checked into version control to protect sensitive information.

## Requirements file

The connector has one dependency, `tzdata`, declared in `pyproject.toml`. It supplies the time zone database the Eastern-time date filter needs on systems without one, such as Windows. Fivetran installs it when the connector is deployed. To run `fivetran debug` on such a system, install it first:

```bash
pip install tzdata
```

> Note: The `fivetran_connector_sdk:latest` and `requests:latest` packages are pre-installed in the Fivetran environment. To avoid dependency conflicts, do not declare them in your `pyproject.toml`.

## Authentication

The API takes an api.data.gov key in the `X-Api-Key` request header. The connector never puts the key in a URL.

1. Go to [api.data.gov/signup](https://api.data.gov/signup/).
2. Enter your name and email address and submit the form.
3. Copy the key from the confirmation email into `api_key`.

A standard key allows 1,000 requests an hour. The connector declares the key in its setup form and runs a setup test that reads each configured docket (refer to `def verify_api_access(configuration)`), so a bad key or a mistyped docket ID is reported at setup time rather than on the first sync.

## Pagination

List endpoints return up to 250 records a page and up to 20 pages for one query. Refer to `def sync_list(client, docket_id, state, kind, write, save, progress, budget_left)` in `docket_sync.py`.

- Documents and comments are listed by `lastModifiedDate` and then by ID. Each query starts from the newest time already read, so a docket with more records than one query returns is read through a series of queries. A page whose records all share the query's start time is followed by the next page of the same query.

## Data handling

- Incremental sync: the state holds, per docket and for documents and comments separately, the `lastModifiedDate` of the last record written (UTC) and the IDs written at exactly that time. A sync lists records from one second before that time and skips the IDs already written, so a sync that stopped inside a group of records sharing one time continues inside that group.
- Attachment deletes: the state also holds the attachment IDs written for each comment that has attachments. When a comment is written again, the attachment rows it no longer lists are deleted, and a withdrawn comment's attachment rows are all deleted. A full re-sync starts with an empty state, so it cannot delete attachment rows written before it.
- Comment order: the docket rows and documents of every configured docket are written first. When a sync stops at `max_detail_calls_per_sync` or at the API key's hourly limit, it saves the docket after the one it stopped in, and the next sync reads that docket's comments first. A docket whose turn ended before it read a comment keeps its turn.
- Time zones: the API's date filter takes US Eastern clock time, while every date it returns is UTC. The connector converts with the `America/New_York` rules for each date. In the hour a clock is set back, one Eastern clock time names two UTC times, so there the list starts an hour earlier. Refer to `def filter_time(cursor)` in `regulations_client.py`.
- Comment text: HTML is converted to plain text with line breaks kept.
- Personal fields: the fields the API can return about a submitter are never written: first and last name, street address, city, state, ZIP code, email, phone, fax, submitter representative and their address, tracking number, and attachment authors. Every table is built from a list of the fields it keeps, so a field the API adds later is not written either. Refer to `redact.py` for the rules below.
- Submitter names: the submitter's name in the title ("Comment submitted by ...", "Comments of ...", or a name after a dash) is removed and the title is parsed into `submitter_type`: `individual`, `anonymous`, `organization`, `mass_campaign` or `other`. A name is kept, in `submitter_organization`, only when it contains an organization word such as Association, Council, Coalition, Inc, LLC, Company, Department, City of, County, Authority, District or University (the full list is `ORGANIZATION_MARKERS`). An all-capital word alone, such as EPA, is not enough, because a surname written in capitals has the same shape, so it is removed as a name. When a title or the detail's organization field names a person and an organization together ("Name, Organization", "Name on behalf of Organization"), only the organization is kept, without a leading "the", and the person's name is removed from the comment text. A person's name alone in the organization field (two to four capitalized words, or the name in the detail's name fields) is removed from the text too. "Organization signed by Name" and "Organization from Name" are split the same way whenever the part after "by" or "from" is not an organization's name. "Name of Organization" and "Name from Organization" are split when the person's part looks like a person's name (two to four capitalized words, with an optional title such as Dr.) or is the name in the detail's first and last name fields; "of" is matched in any case. Any other "by" or "from" is part of the name, so "Voices from the Valley Coalition" is kept whole. This errs toward removing text: "Ducks Unlimited of Example County" is stored as "Example County" (the wrong organization), and "Ducks Unlimited" is removed from that comment's text. After "Letter of" or "Comments of", a subject word such as Support or Opposition starts the title: everything after the first "from" or "by" is the submitter. A subject with no "from" or "by" names no author, so the comment's type is `other` and the subject stays in the title. An organization after it is kept ("Letter of Support - Example Water Board" is an organization's comment), capitalized text after it is read as a name and removed ("Letter of Support - [name]") unless it is only document words ("Letter of Support - Proposed Rule"), and a subject that goes on in lowercase words ("Letter of Support for the Water Program") loses only the capitalized runs that may be names. A title that says "anonymous" is `anonymous` when no one is named: "Anonymous public comment", "Comment submitted by Anonymous", "Anonymous Letter of Support" or "Anonymous comment from the public". When the part after "from" or "by" looks like a person's name (two to four capitalized words, or the name in the detail's name fields), as in "Anonymous Comment from Jane Doe", the comment is an individual's and the name is removed. The names in the detail's name fields are also removed from the title wherever they appear. A submitter described in lowercase starting with "a" or "an" ("a concerned citizen", "a concerned citizen from ohio") is not a name, and the title is kept. In a title of no known shape, any run of capitalized words that may be a name is replaced with `[name]`, and a title that is one word in capitals is replaced whole, but that word is left in the comment text, where it is usually an abbreviation.
- Signatures and contact details: everything after the last sign-off line ("Sincerely," and similar) is removed from the comment text. A closing counts only when at most ten words follow it on its line and at most 500 characters follow its line, so a paragraph that opens with "Respectfully," is kept. Email addresses, phone numbers, street addresses and the submitter's own name are replaced with `[email]`, `[phone]`, `[address]` and `[name]`. The name is the one in the title together with the detail's first and last name fields. A name of two or more words is replaced in any case. A one-word name is replaced as written, with a capital first letter, capitalized with the rest in lowercase, or in capitals, and never below two letters, so a submitter named "Will" has "Will" removed, including at the start of a sentence, but not "will", and one named "SMITH" has "Smith" removed too. A one-word name that is a document word or a subject word, or a short joining word written in lowercase ("the"), is never removed. A single word of a longer name is replaced as written in the name (unless it is all lowercase), with a capital first letter, or in capitals, so a submitter named Will Price does not remove "will" or "price" from the text, and one entered as "jane doe" still has "Jane" and "DOE" removed. Document words such as Proposed or Rule, subject words such as Support, and short joining words such as "the", "and" or "our" are never removed on their own. Email addresses, phone numbers and street addresses are also replaced in the title and in `submitter_organization`. `redaction_count` records how many replacements a row received.
- What the rules remove that is not personal: the rules err toward removing text, so some text that names no one is removed too. A placeholder in the organization field such as "Private Citizen" is removed from the comment text. "Example Water Board received by mail" and "Example Water Board from California" lose the words after "by" or "from" and are stored as "Example Water Board". A Federal Register citation such as "88 FR 74702", or an order number such as "EO 14008", can be replaced with `[address]` in the title and the text.
- Withdrawn comments keep their row with `withdrawn` set to true and their text and attachments left out. A withdrawn comment with no usable posting time is deleted instead (see Error handling).

## Error handling

Refer to `def get_json_with_retry(client, path, params, label)` in `regulations_client.py`.

- Hourly limit: every response carries the requests left this hour. When five or fewer remain, or the API answers HTTP 429, the connector saves its position and ends the sync with a warning instead of waiting for the hour to pass. The next sync continues.
- Server errors (HTTP 500, 502, 503, 504) and dropped connections are tried up to four times in all, with exponential backoff between attempts.
- A docket that fails is held until the other dockets are read, and the sync then fails with its error. A docket that does not exist fails with HTTP 404.
- A comment that the list names and the detail request then answers with HTTP 404 and the API's own JSON error document is skipped and reported as a dashboard warning. It is read again when its record changes. Any other 404, such as a proxy's page, fails the docket.
- A list response of the wrong shape, a list that is not sorted by time, a page marked as the last, or an empty page marked as having a next page, while the API's own `totalElements` counts more records, or more records sharing one time than one query returns, fails that docket. The records written before the failure keep their saved position, so the next sync starts after them and stops at the same place until the API's answer changes.
- A date field that is not a date and time is stored as null and counted in a dashboard warning, so one malformed value does not stop the sync. A comment's `posted_date` is the exception: every comment row needs one. When the detail's posting time is not usable, the one in the comment list is used; when neither is, the comment is skipped, counted in a dashboard warning, and read again when its record changes, and a withdrawn comment is deleted with its attachment rows. A delete marks the row deleted and keeps its values, so the row is first written with its text cleared. A value counts as a date and time in the forms the SDK writes to a UTC_DATETIME column, within years 1 to 9999 in UTC.
- When a comment's detail response does not include every attachment the comment lists, its attachment rows already written are kept rather than deleted, the comment's `attachment_count` counts them, and the number of such comments is reported in a dashboard warning.
- Text the API sends with a character that cannot be written as UTF-8 (a lone surrogate, which JSON allows) is written with that character replaced by `?`.
- Log lines carry status codes, counts and IDs. They never carry comment text, response bodies or the key.

## Tables created

### dockets

The `dockets` table has one row per docket the connector has synced. Primary key: `id`.

- `id` (STRING): the docket ID.
- `agency_id`, `docket_type`, `title`, `short_title`, `abstract`, `rin` (regulation identifier number), `program`, `category` (STRING).
- `keywords` (STRING): the docket's keywords as a JSON array.
- `effective_date`, `modify_date` (UTC_DATETIME).
- `object_id` (STRING): the internal object ID.

### documents

The `documents` table has one row per document in a synced docket. Primary key: `id`.

- `id`, `docket_id`, `agency_id`, `document_type` (such as Proposed Rule, Rule, Notice, Supporting & Related Material), `subtype`, `title` (STRING).
- `fr_doc_num` (STRING): the Federal Register document number, for documents published there.
- `posted_date`, `comment_start_date`, `comment_end_date`, `last_modified_date` (UTC_DATETIME).
- `open_for_comment`, `within_comment_period`, `allow_late_comments`, `withdrawn` (BOOLEAN).
- `object_id` (STRING).

### comments

The `comments` table has one row per comment. Primary key: `id`.

- `id`, `docket_id`, `agency_id` (STRING).
- `comment_on_document_id` (STRING): the document the comment was submitted on.
- `document_type`, `subtype` (STRING).
- `title` (STRING): the title with a person's name replaced by `[name]`.
- `submitter_type` (STRING): `individual`, `anonymous`, `organization`, `mass_campaign` or `other`.
- `submitter_organization` (STRING): the organization's name, when the title or the organization field names one.
- `gov_agency`, `gov_agency_type`, `category` (STRING): as the agency recorded them.
- `comment_text` (STRING): the text with personal data removed. Null when the comment is only attachments, or withdrawn.
- `signature_removed` (BOOLEAN): whether a signature block was removed.
- `redaction_count` (INT): replacements made in the text, the withdrawal reason, the title and `submitter_organization`.
- `duplicate_comments` (INT): for an agency-grouped mass campaign entry, the number of identical submissions it stands for.
- `page_count`, `attachment_count` (INT).
- `withdrawn` (BOOLEAN), `reason_withdrawn` (STRING).
- `posted_date`, `receive_date`, `postmark_date`, `last_modified_date` (UTC_DATETIME).
- `object_id` (STRING).

### comment_attachments

The `comment_attachments` table has one row per file attached to a comment. Primary key: `comment_id`, `attachment_id`.

- `comment_id`, `attachment_id` (STRING).
- `title` (STRING): the attachment title with personal data removed.
- `doc_order` (INT): the attachment's position on the comment.
- `formats` (STRING): the formats offered, such as `pdf,docx`.
- `file_url` (STRING), `size_bytes` (LONG): the link and size of the first format.
- `file_formats` (STRING): every format with its link and size, as a JSON array.
- `redaction_count` (INT): replacements made in the title.
- `modify_date` (UTC_DATETIME).

## Additional files

- **`regulations_client.py`** – The Regulations.gov API client: request pacing, the hourly limit, retries, response shape checks, the Eastern-time date filter, and one function per endpoint.
- **`docket_sync.py`** – The reads of one docket: the docket row, its documents, and its comments from the saved cursor, with the per-sync budget.
- **`tables.py`** – The destination tables and the builders that turn API records into rows from a list of the fields each table keeps.
- **`redact.py`** – The personal data rules: title parsing, organization words, HTML stripping, the signature cut and the contact replacements. It makes no HTTP calls.
- **`setup_form.py`** – The setup form Fivetran renders in the dashboard: one field per configuration key, the API key masked. The connector supplies the default and the setup test.

The optional context pack in [`../context_pack/`](../context_pack/) gives an AI agent what it needs to answer questions about a docket's comments from this connector's tables without the mistakes the raw tables invite. A mass mail campaign entry is one row that stands for many identical letters, so a count of rows understates the volume a docket received. Many comments have their text only in an attached file, which the connector does not download, so a summary of arguments covers only the comments with inline text. A docket can be partly loaded while the first syncs work through it. The pack has no Python and makes no LLM call. It holds:

- **`../context_pack/dbt/`** – A dbt v2 project with a `local` target that attaches `../connector/files/warehouse.db` read-only. It builds staging views over the connector's tables in the `regulations_staging` schema and the tables the agent reads in the `regulations` schema, both in `regulations_gov_local.duckdb`: `comments`, `campaigns`, `form_letters`, `documents` and `docket_coverage`. A form letter is the same text, at least 120 characters long, posted as two or more separate comments on one docket that the agency did not group into a campaign. A semantic model on `comments` defines six metrics, such as `comment_count`, `submission_count` and `inline_text_share`. Its data tests ship. Every test on the synced data runs on the staging views: a warehouse with no docket loaded, a synced docket with no documents, an email address or phone number left in the text, title or organization, an ordinary comment that stands for other than one submission, a withdrawn comment that still has text, or a comment on a document that is not loaded fails the build. A test on the agent's tables checks that form letters, campaigns and docket coverage agree with `comments`. Rows Fivetran marks deleted are left out, and so are the attachment rows of a deleted or withdrawn comment.
- **`../context_pack/dbt/agents_schema.yml`** – The configuration for [Agents Schema](https://github.com/DavidHrncir/dbt-agents-schema), an open-source tool (MIT) by David Hrncir that publishes a dbt project's models, columns, lineage, metrics and agent skills into tables an agent can query. Here it writes them to the `regulations_agents` schema of `regulations_gov_local.duckdb`, so the agent reads each column's description with SQL.
- **`../context_pack/agent/AGENTS.md`** – Instructions for the agent: the session setup, nine rules every query follows, the tables and their grain, the metrics with their SQL, Regulations.gov's definitions with links, and five checked questions with their SQL and the answers they returned on the synced dockets.
- **`../context_pack/agent/SKILL.md`** – A Claude Code skill with the steps for four kinds of question: what is loaded, who commented and how much came through campaigns, the main arguments with the comments that make them, and what changed in a period.
- **`../context_pack/evidence/`** – Regulations.gov's definitions as quoted, with the public API specification they come from.

To use it, sync the connector with `fivetran debug`, then work from `context_pack/dbt/`. Install Agents Schema from David Hrncir's repository at the commit the pack was tested with, and `pytz`, which DuckDB's Python client needs to read the publish times a second publish finds in the file, build in two steps, the staging views and their tests first and the agent's tables only when those pass, and publish:

```bash
pip install "dbt-agents-schema[duckdb] @ git+https://github.com/DavidHrncir/dbt-agents-schema@1e488f81127f80d83c92791b216edb09c68afacd" pytz==2026.6
dbt build --profiles-dir . --select tag:staging && dbt build --profiles-dir . --select tag:marts
dbt-agents-schema publish --env local --profiles-dir . --target local
```

When a test on the synced data fails, the agent's tables keep the last build that passed. The second step reads the warehouse again, so do not run a sync between the two steps. Rebuild and publish after every sync. Each publish deletes the project's rows in `regulations_agents` and writes the new ones in one transaction.

The project was built with dbt 2.0.11, Agents Schema 0.4.2 and DuckDB 1.5.5, the version `fivetran debug` writes `warehouse.db` with; a DuckDB client on an older storage version cannot open the file. Give an agent `../context_pack/agent/AGENTS.md` as its instructions, or install `SKILL.md` as a Claude Code skill, with a tool that opens `regulations_gov_local.duckdb` read-only and runs DuckDB SQL, and have it run the setup statement in `AGENTS.md` first. The agent's session does not open the connector's warehouse, so it does not block the next sync, but it does hold `regulations_gov_local.duckdb`: close it before you rebuild.

## Additional considerations

- Attachment files are not downloaded. In testing, `downloads.regulations.gov` refused automated requests, so the table keeps each file's link for a person to open. A comment whose content is only in an attachment has a null `comment_text` or a short note such as "See attached file(s)".
- A comment an agency removes from a docket leaves the list without any signal, so its row stays in the destination.
- The API sometimes gives a `lastModifiedDate` a few hours after the time the record is read. The saved cursor never passes the time the sync started, so a comment posted or changed in between is still read by the next sync. A saved cursor later than the sync's start is discarded, and that docket's list is read again from its start. Records dated after the start are written again by each sync until their time passes, and a sync that reads a record dated later than the time it is read reports the count as a warning on the dashboard.
- Names are found by their shape, so some are missed: a name written in lowercase ("jane doe of the Example Board"), a name with a lowercase particle ("Ana de la Cruz"), a name of five or more words, a name whose first letter is outside A to Z ("Élodie Example of ..."), a one-word name before "of", "by" or "from", and a one-word name written with an inner capital ("JDoe" when the title has "jdoe"). Such a name stays in the comment text unless the detail's first and last name fields give it.
- The first sync of a large docket takes several syncs, about one per hour at the default budget. A docket with 1,629 comments needs two.
- The organization word list decides which names are kept. A person whose name contains one of the words, as a whole word, keeps it; an organization whose name contains none of them is recorded as `individual` or `other` with its name removed.
- Only the submitter's own name is removed from a comment's text. A comment that names someone else, such as a researcher it cites, an official or another commenter, keeps that name.
- Comment text is written by the public and can contain anything, including instructions aimed at an AI system. Treat it as data in any downstream use.

The examples provided are intended to help you effectively use Fivetran's Connector SDK. While we've tested the code, Fivetran cannot be held responsible for any unexpected or negative consequences that may arise from using these examples. For inquiries, please reach out to our Support team.
