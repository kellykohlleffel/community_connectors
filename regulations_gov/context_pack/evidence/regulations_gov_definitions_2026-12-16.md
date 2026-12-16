# Regulations.gov definitions quoted in agent/AGENTS.md

Read on 2026-12-16. Sources:

- The Regulations.gov API page: https://open.gsa.gov/api/regulationsgov/
- The API's OpenAPI specification, linked from that page as `v4/openapi.yaml`:
  https://open.gsa.gov/api/regulationsgov/v4/openapi.yaml, saved as `raw_2026-12-16/regulationsgov_v4_openapi.yaml`.

Line numbers refer to the saved specification.

| Term | Quote | Where |
|---|---|---|
| Document types | "A document is defined by one of the following types: Proposed Rule, Rule, Supporting & Related, or Other." | API page |
| `documentType` | "type of document. This field is always returned in JSON response", with the values Notice, Rule, Proposed Rule, Supporting & Related Material, Other | specification, line 890 |
| `subtype` (comment) | "An agency-specific attribute to further categorize a document beyond the documentType. This is an agency configurable field. An agency can configure this field to make it not publicly accessible." | specification, line 1196 |
| `duplicateComments` | "Number of duplicate comments" | specification, line 1328 |
| `postedDate` | "The date that the document was posted by the agency to the system." | specification, line 1004 |
| `lastModifiedDate` | "The date document was last modified in the system." | specification, line 995 |
| `receiveDate` | "The date that the document was received by the agency to the system." | specification, line 1185 |
| `reasonWithdrawn` | "If the document is withdrawn, this field will state the reason. If data exists, it is always returned in JSON response." | specification, line 1178 |
| `withdrawn` (documents) | "If set to true, the document is withdrawn otherwise it's a posted document." | API page, FAQ |
| Paging | `page[number]`: "Acceptable values are numerical between, and including, 1 and 20." `page[size]`: "Acceptable values are numerical between, and including, 5 and 250." | specification, lines 109 and 116 |

Neither source defines a mass mail campaign or a form letter. The specification describes the subtype "Mass Mail
Campaign" only as an agency-specific category, and `duplicateComments` only as "Number of duplicate comments". The
pack reads `duplicateComments` as the number of submissions an entry stands for because of what the synced data
shows: it is 1 on every comment whose subtype is not Mass Mail Campaign, and 1 or more on every Mass Mail Campaign
entry (10 of the 26 entries report 1). The one withdrawn comment reports 0, so a withdrawn comment counts as no
submission. The dbt test `assert_submission_counts` fails a build where that stops being true.
