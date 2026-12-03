---
name: sumidashi-docs
description: Renders the design model in `sumidashi/model/` into a readable, searchable, cross-linked static HTML site in natural professional Japanese, written to `sumidashi/site/` (it builds files; it does not deploy or host them), after polishing the Japanese values so they do not read like translated or machine-written prose (a request to only regenerate the site skips the polishing). Use after sumidashi-modeling, or when the user asks to turn the design model into browsable HTML design documents (システム概要, 概念データモデル, ドメインモデル, 業務フロー, 機能一覧, 用語集, オントロジー). Also use, in text-only mode, when the user asks to make the Japanese of design documents more natural, even without a sumidashi workspace.
---

# Sumidashi Docs

Third of three skills: sumidashi-intake (evidence) → sumidashi-modeling (structured model) → **sumidashi-docs** (Japanese HTML site).

Two jobs: (A) make the Japanese good, (B) build the site with the bundled script. The YAML in `sumidashi/model/` stays the source of truth. Never hand-edit generated HTML; change YAML and rebuild, otherwise site and model drift apart on the next run.

## Choose the mode

Do what the request asks for, no more. Decide the mode before touching any file:

- **Site mode**: `sumidashi/model/` exists and the user wants the documents made, or made readable (first build, "HTMLにして", "文章を整えて"). Do A, then B. When the request names pages or artifacts (「用語集の日本語を直して」), limit A to the YAML behind them.
- **Rebuild mode**: the site exists and the user only wants it regenerated (the model changed, a build option is wanted, 「再生成して」「共有用に出して」). Do B only: no wording pass, no YAML edits. If the build output shows wording problems, report them and offer A.
- **Text-only mode**: the user wants design-document Japanese improved and there is no sumidashi workspace (a Markdown spec, a Word file, pasted text). Apply section A to their text, in their file and format, and skip everything about YAML, validation and the build.

## Before starting (site and rebuild mode)

1. Read `sumidashi/state.md` and `profile.yaml`.
2. Copy `scripts/build.py`, `scripts/diagrams.py` and the whole `assets/` folder from this skill to `sumidashi/tools/` (overwrite older copies). The build imports `diagrams.py`, imports `validate.py` from the same folder (sumidashi-modeling puts it there; copy it from that skill if it is missing or older than 2.2.0), and looks for `assets/` next to itself.
3. In site mode, run `python sumidashi/tools/validate.py sumidashi --stage N` (N = the last stage reached, from `state.md`) before the wording pass. If it reports errors, go back to sumidashi-modeling: wording a model that fails validation is wasted work. The build runs the same validation again and refuses to build on errors, because a site built from a broken model spreads broken links.

## A. Japanese quality pass

Review the Japanese values in `model/*.yaml` that the request covers (all of them on a first build) and fix them in the YAML. Then write `sumidashi/model/narrative.yaml`: one lead paragraph per page under `pages:` (keys: index, actors, changes, glossary, data-model, domain-model, ontology, flows, functions, traceability, issues, sources). A lead says what the page shows and what to look at first, for that page's reader. Background, purpose and principles already live in `overview.yaml`; do not repeat them in the narrative.

**Wording, not meaning.** This pass changes how things are said, never what is decided. Do not rename glossary terms, entity names or flow and function names, and do not change a definition's meaning, without asking the user: those were approved at modeling gates. List every edit to a `reviewed` item in `state.md` under 文言修正 so the reviewer can see them. An edit that would change meaning goes back to the user as a question.

Rewording a `reviewed` item changes what the user approved, so when `model/_baseline.yaml` exists the validator lists it among the items to review again (変わった項目), and the site shows it on the top page and in the issues page. That is intended: the user confirms the new wording. At the end of the pass, tell the user which `reviewed` items you reworded (the 文言修正 list). After their OK, run `python sumidashi/tools/validate.py sumidashi --stage N --baseline --approve ID,ID` with those IDs, then build. Without their OK, build anyway and say that those items wait for their confirmation.

Write in Japanese from the start. If you notice yourself composing an English sentence and converting it, stop and begin from what a Japanese engineer would say to a colleague.

### Register

- `style: dearu` (default): body in である調. `desumasu`: body in です・ます調. Never mix within the site.
- Headings, table cells and list items: noun-ending (体言止め) or plain form, no trailing 。. Keep one form within a list or column.
- Definitions, descriptions and summaries: full sentences ending in 。.

### Patterns to remove

| Avoid | Write instead |
|---|---|
| 〜することができる / 〜することが可能である | 〜できる. For what the system does, state the action plainly: 〜する |
| 〜において / 〜に関して / 〜に対して の連続 | 〜で / 〜の / 〜に |
| 本システムは / それは / 私たちは (obvious subject) | Drop it |
| AのBのCのD | Break up with a verb; at most two の in a row |
| 〜と考えられる / 〜と言える (habitual hedging) | State it. Hedge only where the uncertainty is real, and say what is uncertain |
| 以下の通りです / 以下に示します + colon | A noun label, or no lead-in |
| 「——」 and 「：」 inside sentences | Rewrite the sentence |
| Decorative bold, emoji, 「」 for emphasis | None. Bold only a term at its definition |
| 重要な / 効果的な / シームレスな / 包括的な / 最適な | The concrete fact or number, or delete |
| ソリューション / ケイパビリティ / アセット and similar loanwords | The Japanese word. Keep established terms (マスタ, ロット, バッチ) |
| AではなくB / 3つの観点 used as a stock frame | Say B directly |
| Summary sentence repeating the paragraph | Delete |

### Notation

- Full-width 、。 and （）「」 in Japanese text; half-width alphanumerics; no space between Japanese and half-width characters.
- Katakana long vowel kept: ユーザー, サーバー, コンピューター.
- Hiragana for および, または, ただし, すべて, できる, 〜ごと.
- Numbers as digits with units (3件, 5営業日); kanji in idioms (一時的, 一覧).
- Sentences under about 80 characters; one idea per sentence; at most three 、.
- No ASCII-art diagrams or text-drawn trees anywhere. Use tables, lists, numbered steps or rendered diagrams.

### Terminology

- Use glossary preferred terms only. Replace `aliases` and `avoid` words everywhere outside the glossary's own alias fields (the validator lists them).
- Same verb for the same operation across flows and functions (登録する, 発行する, 承認する). Do not vary for elegance; in a specification, variation reads as a different operation.

### Examples

Before: 本システムにおいては、ユーザーは製造指図の発行を行うことができます。
After: 生産管理担当が製造指図を発行する。

Before: 現品票とは、現品の管理のための重要な役割を果たすものです。
After: 工程間を移動する現品に付け、品目・ロット・数量を示す票。

Before: 以下の通り、3つの主要な課題が存在しています：
After: 現行業務の課題

### Check loop

1. Mechanical: the build writes regex lint hits to `sumidashi/site/_lint.txt` (the patterns above, mixed register, sentence length, too many 、) and every Japanese value with its location to `site/_lint_text.md`. If textlint with `textlint-rule-preset-ja-technical-writing` and `@textlint-ja/textlint-rule-preset-ai-writing` is already installed, run it on `_lint_text.md`; do not install packages without asking. If a dedicated natural-Japanese writing skill is installed, apply it to `narrative.yaml`.
2. Judgment: triage each hit. Rewrite the sentence; do not swap words blindly, because a mechanical replacement often leaves a worse sentence. A rule that misfires on a domain term is ignored and noted in `state.md`.
3. Read each page's prose once as its Japanese reader would: is the conclusion first, is anything said twice, would a 現場 person use these words? Linters catch surface patterns only; translation-like structure is caught only by reading.

Rerun `validate.py` after the pass; wording edits must not introduce errors.

## B. Site build

```
python sumidashi/tools/build.py sumidashi [--stage N] [--date YYYY-MM-DD] [--redact-quotes] [--share] [--link-sources]
```

The script first validates the model with `validate.py` up to `--stage N`, or else up to the last stage whose files all exist, and stops on any error without touching the site. Without `--stage`, a file of a later stage next to a missing one also stops it, naming the missing file: add the file, or pass `--stage N` when a partial build is intended. The validation covers `profile.yaml`, `model/narrative.yaml` and the evidence records too, and the site is rendered from exactly what the validator loaded and checked (`model/*.yaml` of those stages, `narrative.yaml`, `profile.yaml`, `questions.yaml`, `sources/index.yaml` and `evidence/`); no file is read a second time. It writes `sumidashi/site.new/` and checks every link and id. Only a clean check replaces `sumidashi/site/`; otherwise the old site stays and the failed output is left in `site.new/` for a look. It exits 1 on a validation error, a missing file before a later stage's file, a broken link, a duplicate id or (with `--link-sources`) a missing source file. Pages of artifacts beyond the validated stage say that the artifact is not made yet.

### What the site gives its readers

The site is written for two readers: people on the business side, who need to see what changes for them, and reviewers, who need to see what is decided, what is guessed and what is open. Pages are grouped in the side navigation:

| Group | Page | What a reader gets |
|---|---|---|
| 概要 | `index.html` システム概要 | Purpose and background, the questions waiting for an answer, key counts, problems linked to goals, scope in and out, context diagram, how much each flow changes, principles and constraints, review progress and basis mix |
| | `actors.html` 利用者別ビュー | For each person and external system: the steps they do in every flow, the decisions they make, the functions they use |
| | `changes.html` 変わること | New, changed and removed steps with the problem each one solves and the current way of working, quoted from the evidence |
| ことばとデータ | `glossary.html` 用語集 | 五十音 index, filter and context chips, definition, aliases, words to avoid, what the term names, flows it appears in |
| | `data-model.html` 概念データモデル | Overall ER diagram, per-context ER diagram with attributes and neighbouring entities, entity cards with attribute table (区分値・例), relationships in plain sentences, state diagram (or the list of states, when no transitions are defined), who reads and writes it |
| | `domain-model.html` ドメインモデル | Context map, contexts, event flow (functions → events → policies → functions and flows), aggregates with invariants, events, policies as 「このとき → こうする」 |
| | `ontology.html` オントロジー | Operations diagram (actors → action types → object types they create or change → questions that read them), object types with properties and links, action types with effects, competency questions with their answer path, the properties that hold the answer, the filters and the expected answer |
| 業務と機能 | `flows.html` ToBe業務フロー | Flow tiles, then per flow: trigger, outcome, goals, frequency, swimlane diagram, step table, removed steps, events raised |
| | `functions.html` 機能一覧 | Counts by type, sortable and filterable table with CSV, cards per function with steps, inputs, outputs, rules and CRUD |
| 横断 | `traceability.html` トレーサビリティ | Coverage figures, the problem → goal → flow → function → entity trace diagram, matrices, validator warnings |
| | `issues.html` 未決事項・前提 | Questions as decision cards (what to decide, recommendation or what is assumed, evidence, the items that depend on it), answers and the affected items that do not reflect them yet, the review queue, and the items to look at again because their evidence changed since the last approval |
| | `sources.html` 根拠資料 | Source and evidence statistics, inventory, every evidence record with where it is used |

The richer the model, the richer these pages: step `description`, flow `frequency`, function `inputs`/`outputs`/`rules`, attribute `description`/`values`/`example` and entity `volume` all appear when present (schema.md). If a page looks thin, the fix is usually in the model, not in the build.

### Diagrams

Every diagram is drawn by `diagrams.py` at build time as static SVG, with layouts chosen for reading rather than generality:

- **Process diagram** (flows): BPMN 2.0 style, drawn horizontally. One pool per flow with its name written vertically; one lane per person, system and external system, lane names written vertically (縦書き) in the left header; steps run left to right. Start event (thin circle, trigger below), end event (thick circle), intermediate events (double circle); tasks are rounded boxes with a type marker (person = user task, hand = manual task, gear = system / service task); decisions are exclusive gateways (diamond with X, question beside it) with conditions on the outgoing flows. All sequence flows are solid and orthogonal; loops back run along the lane's bottom (or top) gutter into the earlier step. 新規 and 変更 follow the step ID. A symbol key sits under each diagram.
- **ER diagram** (data model): layered so that masters sit above the records that refer to them; entity boxes show kind, name and attributes (◆ = identifying); crow's-foot ends with a legend; entities of other contexts drawn dashed. Relationship lines are orthogonal with rounded corners and as few bends as the boxes allow (straight when the ends can line up, else one step, two only to get round a box); every horizontal run has its own track between two rows, and lines leave and enter the boxes straight so the crow's feet sit clear of the bends. The overall diagram lays each context out on its own as a soft, tinted region (no hard frame; upstream contexts first, regions packed in rows), and draws every relationship between the real boxes: lines across contexts are routed by an orthogonal router (A* on a sparse grid) around boxes and labels through the space between the regions, with as few bends, overlaps and crossings as it can find.
- **State diagram** per entity: states, transitions labelled by the function or event that causes them, only the states the model lists in `terminal` double-framed (a state with no way out that is not listed is drawn dashed and noted as undefined, never guessed to be final). Short lifecycles (up to six states) sit in one row; longer or branching ones are laid out top-down. Only the transitions in the model are drawn; an entity with states but no transitions gets the list of its states and a note that the transitions are not defined, never arrows guessed from the order of the states.
- **Operations diagram** (ontology): four columns, actors → action types → object types → competency questions; each link is one S-shaped curve between neighbouring columns, coloured by what it means (実行する, 作成する, 変更する, 質問の起点と答え); unanswerable questions are dashed red boxes with the reason. There is no object/link graph: it would repeat the ER diagram, since object types and link types mirror entities and relationships.
- **Context diagram, context map, event flow**: layered boxes and labelled orthogonal arrows, coloured by role (event-storming colours for the event flow). Unconnected groups are laid out separately and packed in rows; a chain that would become a thin strip is turned to the direction that fits a page. The context map wraps a long upstream-to-downstream chain into rows read left to right, with the relation type on each arrow and what crosses the boundary in its tooltip and the table.
- **Trace diagram**: five columns from problems to entities; hovering an item highlights only its chain.

All diagrams keep text as real text (searchable, printable, crisp at any zoom), follow the light and dark theme, and link every box to its detail. site.js adds zoom (buttons; the mouse wheel in full screen, or on the page once the diagram is clicked, so page scrolling never gets caught; Ctrl/Cmd + wheel and pinch at any time), pan (drag), fit, fullscreen, SVG download and hover highlighting. No external library is used or downloaded. Labels are escaped, wrapped and truncated with the full text in a tooltip, so a long name never breaks a layout.

### Guarantees you do not need to re-check by hand

- Static HTML for all content; JavaScript only adds behaviour. Pages work from `file://` and offline.
- Every value is HTML-escaped and `data.js` is JSON-escaped, so source text cannot inject markup.
- Deterministic: the same YAML and the same `--date` give byte-identical output. The header date comes from `--date`, else `SOURCE_DATE_EPOCH`, else today.
- Every item has an anchor equal to its ID; every ID shown is a chip with a hover card (name, kind, summary, basis); each card shows 使用箇所 grouped by kind; basis badges 根拠あり／推定／提案 with a filter in the top bar.
- Glossary auto-link on the first occurrence of each preferred term per card, longest match first; an ambiguous term is linked only where its context decides.
- Search (Ctrl+K or /): NFKC normalization, katakana folded to hiragana, character bigrams plus single-character and exact-ID matching, results grouped by kind.
- Exports: `exports/functions.csv` (UTF-8 with BOM for Excel) and `exports/ontology.json`.

### Sharing

The site is made to be passed around, so check what it carries before handing it over. "Restricted" below means a source with `sensitivity: restricted` and every source derived from it or a version of it (`derived_from`, `version_of`), whether or not that source is marked itself.

- Default build (for the team that owns the materials): evidence `quote`s are included, except those of restricted sources. Statements, locators, paths and summaries of restricted sources are shown; their evidence records are found in search by ID only.
- `--redact-quotes`: no quotes at all.
- `--share` (for anyone outside that team): written to `sumidashi/site-share/` (with its own `site-share.new/`), so it never overwrites the internal `site/`. No quotes at all, and for restricted sources and their evidence nothing but the IDs: path, kind, tense, authority, date, summary, skip reason, relations, statements and locators are replaced by 「（非公開）」 or 「―」 in the sources and evidence views and in search. The IDs stay, so a reviewer with access to the workspace can still trace every item. `_lint.txt` and `_lint_text.md` are not written. Text the team wrote in the model (descriptions, questions) is NOT scrubbed: the build prints a warning listing the items whose evidence comes only from restricted sources. Read their wording with the user, and reword anything transcribed from a restricted source, before the site leaves the team. The side bar says the site was built for sharing. Use it whenever the site leaves the team, and ask the user when unsure who will read it.
- Source paths are shown as text. `--link-sources` turns them into links to the raw files, resolved from the project root (the folder that holds `sumidashi/`, or `source_root` in `profile.yaml`) wherever the build runs, and fails the build when a linked file is missing. Use it only for a site that stays on the same machine or share; it cannot be combined with `--share`, and restricted sources are never linked.

## Verify before delivery

1. `build.py` exits 0 (validation and link check clean); every `_lint.txt` hit is triaged.
2. Open the pages (browser tool or screenshot if available; when local files open only as snapshots, serve `sumidashi/site/` with `python -m http.server`). Look at every process diagram: arrows do not cross boxes, branch labels are readable, lane names read top to bottom, nothing is cut off. Look at the overall ER diagram: lines do not run on top of each other. A search for a Japanese term and for an ID both return results; tables scroll rather than squeeze.
3. Read `index.html` and one flow as a first-time reader. Is it clear in two minutes what the system is for and what changes?

Report to the user in Japanese: where the site is, pages built, what to review first (未決事項, 提案 items, aggregates awaiting review, items whose evidence changed), lint hits left and why, pages that look thin because the model lacks optional detail, and whether the build is fit to share outside the team (built with `--share` or not). In rebuild mode, keep the report to what changed. Update `state.md`.
