# Tests

```
python tests/run_tests.py
```

Requires Python 3 and PyYAML (tested with Python 3.11, PyYAML 6.0). The browser checks also need Chrome, Edge or Chromium (found automatically, or set `SUMIDASHI_BROWSER`); without one they are skipped with a message. The run copies `sample-project/sumidashi/` to a temp directory, so the sample is never modified.

| Check | What it proves |
|---|---|
| intake check `--final` | The sample evidence base meets the intake schema |
| validate stages 1-7 | Staged validation passes, with later-stage references as warnings only |
| 35 mutations | Each validator rule fires on a deliberately broken copy (and the alias rule stays quiet inside a longer preferred term) |
| build | Link check clean (including duplicate ids), byte-deterministic output, BOM CSV, escaped source text, restricted quotes withheld |
| diagrams | Every page carries the expected SVG diagrams (context, swimlanes, ER per context, state diagrams, context map, event flow, ontology, trace), every SVG is well-formed XML, the send-back branch is drawn as a loop, and a stress copy with markup-hostile labels (`"#;[]{}<b>%%-->:`), a 31-entity context and a 17-node ontology still builds cleanly |
| browser | Opened from `file://` in headless Chromium, the scripts initialise without errors and every diagram gets its viewer (zoom, pan, fullscreen, save) |

`sample-project/sumidashi/` is a small but complete workspace (生産指示システム: 4 sources plus `S-USER`, 25 evidence records, 3 flows including an approval loop and an exception flow, all seven model files with the optional detail fields). Use it as the reference example of every file format, and extend it together with `run_tests.py` when the schema changes.

To look at the generated site:

```
python sumidashi-publish/scripts/build.py tests/sample-project/sumidashi --date 2026-01-01
python -m http.server 8765 --directory tests/sample-project/sumidashi/site
```
