# Experience bank contract fixtures (EB-I03)

- `get_bank.example.json`: what `ExperienceBank.get_bank(sub)` returns for the sample bank in
  `experience_bank.testing.sample_items`. A test fails if the real output drifts from this file.

To test against a real bank in `moto` instead, use `experience_bank.testing.seed_bank(table, sub)`
with the shared table from `froop_keys.testing.create_table`.

Shape: `{docId, status, header: {itemId, source, text} | null, sections: {category: [Section]}, unclassified: [UnclassifiedSection]}`.
A Section has `entries` (each with `fields`, `bullets`, and `subEntries`), `bullets`, and `skillCategories`
(each with `skills`). Every bullet and skill has `itemId`, `source` (the exact LaTeX), and `text` (EB-012, EB-023).
Unclassified sections carry `unclassified: true`; the Matcher excludes them (EB-013).
