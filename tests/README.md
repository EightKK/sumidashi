# Tests

```
python tests/run_tests.py
```

Requires Python 3 and PyYAML (CI runs it with Python 3.9 and 3.13 on Linux and Windows, PyYAML 6.0). The browser checks also need Chrome, Edge or Chromium (found automatically, or set `SUMIDASHI_BROWSER`); without one they are skipped with a message. The run copies `sample-project/sumidashi/` to a temp directory, so the sample is never modified.

| Check | What it proves |
|---|---|
| intake check `--final` | The sample evidence base meets the intake schema; an extracted source without records is an error; wrong types give one diagnostic each (no traceback); a source derived from a restricted one is flagged |
| loading | `check_intake.py` and `validate.py` report a key written twice with its line; a broken `narrative.yaml` or `profile.yaml` stops the build without a traceback and keeps the old site; without `--stage`, a missing file before a later stage's file stops the build and names the file, and `--stage N` builds the intended partial model |
| intake `--record` | Fingerprints of the extracted sources are stored; a later run names the files that changed or disappeared; source paths follow `source_root` in `profile.yaml` when the workspace sits outside the project (so does `--link-sources`) |
| validate stages 1-7 | Staged validation passes, with later-stage references as warnings only |
| 75 mutations | Each validator rule fires on a deliberately broken copy (and the alias rule stays quiet inside a longer preferred term), and no mutation ends in a traceback. They include empty elements in `refs`, `as_is_refs` citing to-be evidence, a send-back loop with no way out, link-type multiplicity, values of the wrong type, competency-question answers and the items that depend on questions; a quoted `"false"` in a boolean, a key written twice, `narrative.yaml` and `profile.yaml` of the wrong shape or style, evidence values outside their enums (a misspelled tense included) or without `locator`, a grounded item resting only on inferred evidence; `terminal` states (not in `states`, with an outgoing transition), an undefined dead-end state, and event `consumers` that disagree with policy `when` in either direction |
| validate `--baseline` | Corrected and added evidence is traced to the items that cite it and the reviewed ones among them, shown on the site; no baseline is recorded while there are errors. Each reviewed item is recorded with its fields and cited evidence: a corrected record or an edit of the item (a field, a flow step) flags it with what changed; the flag survives `--baseline` at a lower stage or without `--approve`; `--approve ID` clears that item only and refuses unknown IDs and steps; an older evidence-only baseline still works |
| build | Validation first (a broken model is not built and the old site stays), link check clean (including duplicate ids), byte-deterministic output, BOM CSV, escaped source text, states without transitions drawn without guessed arrows, a stage-4 model and `--stage`, `--link-sources` resolved from the project root wherever the build runs (a missing file fails and keeps the old site), restricted quotes withheld (derived sources included), `--share` refused with `--link-sources`; `--link-sources` accepts an existing `.html` source and names a missing one; a failed swap of the output folder puts the previous site back; `build.py` copied into `sumidashi/tools/` with its files gives the same site |
| share | `--share` writes `site-share/` only and leaves `site/` untouched (and the other way round); a restricted source and its evidence show their ID and nothing else; no sentinel of a restricted source (path, summary, skip reason, statement, quote, locator) appears in any file of `site-share/`; no `_lint*` files; the build warns about model items resting only on restricted sources |
| states and events | Only states listed in `terminal` are double-framed; an undeclared dead end is drawn dashed with a note; the event table lists a policy derived from `when` once |
| diagrams | Every page carries the expected SVG diagrams (context, swimlanes, ER per context, state diagrams, context map, event flow, ontology, trace), every SVG is well-formed XML, the send-back branch is drawn as a loop, and a stress copy with markup-hostile labels (`"#;[]{}<b>%%-->:`), a 31-entity context and a 17-node ontology still builds cleanly |
| browser | Opened from `file://` in headless Chromium, the scripts initialise without errors and every diagram gets its viewer (zoom, pan, fullscreen, save). A failure shows the browser's exit code and stderr. When the browser returns nothing even for a blank page (a sandbox or policy that stops it), the checks are skipped with that diagnosis instead of failing |

`sample-project/sumidashi/` is a small but complete workspace (生産指示システム: 4 sources plus `S-USER`, 25 evidence records, 3 flows including an approval loop and an exception flow, all seven model files with the optional detail fields, competency questions with their answers, and open questions with the items that depend on them). Use it as the reference example of every file format, and extend it together with `run_tests.py` when the schema changes.

To look at the generated site:

```
python sumidashi-docs/scripts/build.py tests/sample-project/sumidashi --date 2026-01-01
python -m http.server 8765 --directory tests/sample-project/sumidashi/site
```
