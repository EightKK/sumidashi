# sumidashi

[日本語](README.ja.md)

Agent skills for Claude that turn a system's documents and code into an evidence-backed upstream design, written out as a set of browsable HTML documents in Japanese.

Give Claude the materials of a new or renewed business system (requirement memos, spreadsheets, slides, DB schemas, source code, meeting notes). sumidashi reads them into cited evidence, builds a cross-referenced design model from it, and renders the model as static HTML pages in your project:

- system overview (purpose, problems, goals, actors, scope)
- glossary (ubiquitous language)
- conceptual data model
- domain model (bounded contexts, aggregates, domain events, policies)
- to-be business flows
- function list
- ontology (object, link and action types) with competency questions
- traceability, open questions and the sources behind every item

Every item says where it comes from: `grounded` (a source states it), `inferred` (a reading of sources) or `proposed` (a design decision, with its rationale). Every grounded item carries the IDs of the evidence records it rests on, so a reviewer can always ask "where does this come from?" and get an answer.

**The name.** 墨出し (*sumidashi*) is the step on a Japanese building site where carpenters mark the reference lines from the drawings onto the ground and the frame before anything is built. These skills do the same for a system: they draw the reference lines (terms, data, flows, functions) from the evidence before the system is built.

## The three skills

| Skill | What it does | Writes |
|---|---|---|
| `sumidashi-intake` | Inventories the materials, extracts evidence records with IDs (code and schemas included, so it also works for reverse engineering), consolidates terms, and lists conflicts, gaps and questions | `sumidashi/sources/`, `evidence/`, `questions.yaml`, `intake-summary.md` |
| `sumidashi-modeling` | Builds the model in seven stages, each checked by a validator that cross-checks the layers: flows against functions, functions' CRUD against entities and action types, competency questions against the ontology | `sumidashi/model/*.yaml` |
| `sumidashi-docs` | Polishes every Japanese value so it does not read like a translation, then renders the HTML documents and lints their Japanese | `sumidashi/site/` |

They share one workspace, `sumidashi/`, in the project they are used in. `sumidashi/state.md` records progress and decisions, so work can stop and resume in a new conversation.

Between stages the skills stop at gates and ask you to review: open questions, assumptions, and the parts of the model that need a human decision. You can also tell Claude to go through without stopping; blocking questions are then answered with the recommended option, marked as assumptions and listed on the front page of the documents for later review. Each assumption lists the design items that depend on it, so when the answer comes you see what to revisit.

Claude works up to what you ask for: a request for the conceptual data model stops there (with the overview and glossary it needs) and offers the rest; a request to regenerate the documents only rebuilds them.

When materials change after a review, the intake check names the files that changed since they were read, and the validator lists the evidence added or corrected and the design items that cite it. Each approved item is compared with what was approved, so a corrected source or a later edit of the item (a wording fix included) flags it, with what changed, until the user approves it again.

For DDL and Excel files, `sumidashi-intake` ships `extract.py`, a standard-library script that writes `sources/derived/<S-ID>/extract.yaml` (tables, columns, keys, sheets, headers and cell ranges, each with a locator evidence can cite, plus the ranges it did not read) and one TSV per sheet. When such a file changes, rerunning it shows which parts changed and which evidence records to read again.

Business rules (`BR-###`) are written once and cited by aggregate invariants, flow branches, functions and action types. Flow branches and steps can state the entity state they test and set, and the validator follows each branch to the state changes after it and names the rule a path breaks (for example, a started work order reaching the step that cancels it).

Competency questions double as acceptance tests: give a question a point in time, a grouping unit, filter values and cases with the data they assume, and the validator computes the simple ones against the expected answer and names the questions the model cannot answer, with the values it lacks.

## The HTML documents

The output is a folder of static HTML files, `sumidashi/site/`, written into your project. The skills do not deploy or host anything: to share the documents, hand over the folder, or put it on a web server or file share of your choice. The pages use no external library and no network access, so they work opened straight from the file system as well as from a server. Pages: system overview, views per actor, what changes, glossary, conceptual data model, domain model, ontology, to-be flows, functions, traceability, open questions and sources. Search covers terms, IDs and descriptions; every ID links to its definition and shows a card on hover.

Diagrams are SVG generated by the bundled scripts:

- BPMN 2.0 process diagrams, drawn horizontally, with lane names written vertically
- ER diagrams with crow's-foot notation; the overall diagram groups entities in tinted regions per context and routes the lines between contexts around boxes and labels
- state diagrams per entity, context map and event flow
- operations diagram: actors → action types → object types they create or change → the questions that read them
- traceability from problems to goals, flows, functions and data

Diagrams zoom (buttons, mouse wheel, pinch), pan, open full screen and download as SVG. Pages follow the light or dark theme and print.

The build validates the model first and does not build from a model with errors; it replaces the previous site only when its link check passes. To hand the documents to people outside the team, build with `--share`: the site is written to `sumidashi/site-share/` (the internal `site/` is never overwritten), quotes are left out, and sources marked `restricted` (and those derived from them) appear by ID only in the sources and evidence views and in search. Text the team wrote in the model is not scrubbed, so the build lists the items that rest only on restricted sources: read their wording before you share. The lint files are not written.

## Requirements

- Claude with agent skills (developed with Claude Code)
- Python 3.9 or later with PyYAML (`pip install pyyaml`)
- To run the browser checks in the tests: Chrome, Edge or Chromium (optional)

## Install

Copy, or link, the three skill folders into a skills directory, side by side (they refer to each other by relative path):

```sh
# for every project
cp -r sumidashi-intake sumidashi-modeling sumidashi-docs ~/.claude/skills/
# or for one project only
cp -r sumidashi-intake sumidashi-modeling sumidashi-docs <project>/.claude/skills/
```

## Use

In the project that holds the materials, ask Claude in your own words, for example:

> この資料から、新システムの概念データモデルと業務フローを作って
>
> 現行システムのコードと設計書を読んで、上流設計の資料一式をHTMLで作って

Claude picks the skill from the request. The skills copy their scripts into `sumidashi/tools/`, so the workspace can be validated and rebuilt on its own:

```sh
python sumidashi/tools/check_intake.py sumidashi --final
python sumidashi/tools/validate.py sumidashi --stage 7
python sumidashi/tools/build.py sumidashi            # validates, then writes sumidashi/site/
python sumidashi/tools/build.py sumidashi --share    # writes sumidashi/site-share/, to hand outside the team
```

The generated documents are in Japanese. The skills themselves are written in English.

## Try the sample

`tests/sample-project/sumidashi/` is a small, complete workspace for a fictional production-order system (生産指示システム):

```sh
python sumidashi-modeling/scripts/validate.py tests/sample-project/sumidashi --stage 7
python sumidashi-docs/scripts/build.py tests/sample-project/sumidashi
python -m http.server 8765 --directory tests/sample-project/sumidashi/site
```

Then open http://localhost:8765.

## Tests

```sh
python tests/run_tests.py
```

Covers every validator rule with deliberately broken copies of the sample (wrong types included), the intake check, tracing of changed sources and evidence, the build (validation first, determinism, escaping, links, restricted sources and `--share`), the well-formedness and count of every diagram, and the pages' scripts in a headless browser. See [tests/README.md](tests/README.md).

## License

[MIT](LICENSE)
