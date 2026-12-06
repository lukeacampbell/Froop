# Sample resumes (EB-T08)

Shared by experience-bank's tests and delivery's (load them with `experience_bank.sample_files`).
Each `{name}.tex` has a `{name}.expected.json`: what the deterministic parser (EB-T03, EB-T04) must produce.
The person, employers, phone numbers (555-01xx), and addresses (example.com) are made up. The only real name
is Jake Gutierrez's MIT license credit in the copied Jake's Resume preamble.

Files are stored byte for byte (`.gitattributes`: `-text`), because the parser's `source` must be an exact span.

## Expected-output format

- `outcome`: `parsed`, `leftovers` (some sections go to the leftover path, EB-T06), or `failed`.
- Failed files: `reason` is `dangerous_command` (with `command`), `too_large`, `not_utf8`, or `timeout` (EB-T03).
- Parsed files: `headerMissing`, `header` (`{text}` or null), `sections`, and `leftovers` (`{heading, reason}`,
  where reason is `unknown_heading` or `unparsed_content`).
- A section is `{heading, category, entries, bullets, skillCategories}`. Every value is the item's `text` (EB-023).
- An entry is `{entryType, fields, bullets, subEntries}`. `entryType` is `role`, `education`, `project`, or
  `subrole`. Fields are named by their place in Jake's layout: `topLeft`, `topRight`, `bottomLeft`, `bottomRight`
  for `\resumeSubheading`, and `left`, `right` for `\resumeSubSubheading` and `\resumeProjectHeading`.

## Samples

| Sample | Covers |
|---|---|
| `clean` | Jake's full preamble and every section category |
| `jake_preamble` | `\input{glyphtounicode}` in an unmodified Jake preamble is ignored (EB-026) |
| `unrecognized_heading` | "Hackathons" goes to the leftover path |
| `outside_macros` | a known heading with content outside Jake's macros |
| `dangerous_*` (8) | each command in EB-T03 criterion 2, in the body |
| `preamble_dangerous` | dangerous commands only in the preamble still parse (EB-026) |
| `over_1mb` | generated at test time (`sample_files.oversized_upload()`); files over 1 MB stay out of git |
| `invalid_utf8` | a 0xFF byte |
| `no_header` | no header block (EB-014) |
| `other_template` | only `\section*` and itemize |
| `subsubheading` | `\resumeSubSubheading` and `\resumeSubItem` |
| `long` | 48 bullets, too long for one page (DEL-T03) |
| `eb023_rules` | one bullet per EB-023 rule, in order |
| `link_percent` | a raw `%` in `\href` and `\url` addresses isn't a comment, while a `%` after a link, before one, or in an `\href` label still is (EB-023 amendment A, EB-T09). Only in the header |
| `link_percent_items` | a raw `%` in a link address inside a `\resumeItem`, a `\resumeSubheading` argument, and a skills line doesn't cut the argument short, while a `%` after a link, in an `\href` label, before a link, or in a skills line still starts a comment (EB-T10) |

`\{`, `\}`, and `\textbackslash` aren't in any sample yet: EB-023 rules 5 and 9 disagree about them (EB-Q15).
