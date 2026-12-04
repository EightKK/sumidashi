---
name: sumidashi-modeling
description: Builds the upstream design of a new or renewed business system as a structured, cross-referenced model - system overview, glossary (ubiquitous language), conceptual data model, domain model, to-be business flows, function list, and ontology with competency questions. Use whenever the user asks for 概念データモデル, ドメインモデル, ToBe業務フロー, 機能一覧, 用語集, オントロジー or システム概要, or wants requirements and analysis turned into a system design, even if only one of these artifacts is named. Needs the evidence base from sumidashi-intake (runs it first when materials exist but `sumidashi/evidence/` does not); hand results to sumidashi-docs for HTML.
---

# Sumidashi Modeling

Second of three skills: sumidashi-intake (evidence) → **sumidashi-modeling** (structured model) → sumidashi-docs (Japanese HTML site).

You write YAML; code checks it and renders it later. The YAML under `sumidashi/model/` is the single source of truth. This keeps seven artifacts consistent with each other, which is where model-written design documents usually fail: each looks fine alone and they disagree in detail.

## Before starting

1. Read `sumidashi/state.md`, `profile.yaml`, `evidence/_index.yaml`, `questions.yaml`. Load individual evidence files only when you need the detail.
2. If there is no evidence base, run sumidashi-intake first. If the user gave only a short brief and no materials, register the brief as the next free source ID (or as `S-USER` evidence when it came in the conversation), then continue here.
3. Read `references/schema.md`. It defines every field, enum and ID used below; this file explains how to think, schema.md says what to write.
4. Copy `scripts/validate.py` from this skill to `sumidashi/tools/validate.py` (overwrite when the copy's `VERSION` is older). Do not write your own validator.

## Language policy

- YAML keys, IDs and enum values are English. Every human-readable value is Japanese, written directly in Japanese, not translated.
- Use the glossary's preferred term everywhere once it exists. One concept, one word.
- Names are noun phrases (製造指図). Flow steps and functions are object + verb (製造指図を発行する). Domain events are past or passive (製造指図が発行された). Definitions are one or two plain sentences ending in 。 that say what the thing is, not what it is used for.
- Avoid translation-style phrasing: 〜できる, not 〜することができる; 〜で, not 〜において; drop obvious subjects such as 本システムは; no more than two の in a row. sumidashi-docs holds the full style rules.
- `en` and `api_name` are the only English text. They exist for later implementation naming.

## Common fields

Every model item carries `id`, `basis`, `refs`, `rationale`, `status` (schema.md section 3).

- `basis`: `grounded` (evidence states it), `inferred` (reasonable reading of evidence), `proposed` (your design decision). Be honest. A to-be design legitimately contains many `proposed` items; hiding them as `grounded` removes exactly the items a reviewer most needs to see.
- `refs` cite `EV` IDs. A decision the user made in conversation is cited through its `S-USER` record (`EV-USER-####`), so it is `grounded`, not `proposed`. If the record does not exist yet, add it to `evidence/S-USER.yaml` first.
- `status`: `draft` → `reviewed` when the user approves the gate covering the file (set it on every item of that file). Any later change to an item's meaning returns it to `draft`. Once a baseline is recorded, the validator compares every `reviewed` item with what the user approved, so any later edit to it, a wording fix included, is listed with the fields that changed until the user approves it again (see the gate below). To drop an item, set `retired`; IDs are never deleted, reused or renumbered.

## Is the user present?

Assume the user is present. Treat them as absent only when the session is non-interactive (headless or scheduled run) or the user said in this conversation to proceed without checkpoints. A slow reply is not absence; when unsure, stop and ask.

## Scope of the request

Before writing anything, settle the **target stage**: the highest stage among the artifacts the user asked for. Record it in `state.md`.

| Asked for | Target stage |
|---|---|
| システム概要, 用語集 | 1 or 2 |
| 概念データモデル | 3 |
| ドメインモデル | 4 |
| ToBe業務フロー | 5 |
| 機能一覧 | 6 |
| オントロジー, コンピテンシー質問, or "the upstream design" / a whole design set | 7 |

- Stages below the target are inputs, not extra work: entity names are glossary terms, so a conceptual data model needs stages 1 and 2. Keep them as small as the target needs.
- Stop at the target stage. Do not create files of later stages unasked; when the target is reached, say what the next stages would add and offer them.
- When files of later stages already exist, validate at the highest stage present, so that a change to an earlier file does not silently break them.
- When unsure whether the user wants one artifact or the whole set, ask once.

## Stages and gates

Work in this order; each stage feeds the next.

| Stage | File | Gate (standard / full) | Gate (light) |
|---|---|---|---|
| 1. Overview | `model/overview.yaml` | 1 | 1 |
| 2. Glossary | `model/glossary.yaml` | 1 | 1 |
| 3. Conceptual data model | `model/concepts.yaml` | 2 | 1 |
| 4. Domain model | `model/domain.yaml` | 2 | 1 |
| 5. To-be business flows | `model/flows.yaml` | 3 | 2 |
| 6. Function list | `model/functions.yaml` | 3 | 2 |
| 7. Ontology and competency questions | `model/ontology.yaml`, `model/cq.yaml` | 4 | 2 |

After writing a stage, run `python sumidashi/tools/validate.py sumidashi --stage N` with N = that stage, and fix every error. References to IDs of later stages (a flow step naming `F-014` before functions exist) are reported as forward-reference warnings, not errors; they must resolve by stage 7.

At each gate: run the validator, then show the user a short Japanese digest of what was decided, what is `proposed`, the warnings worth their attention (among them the approved items listed as changed since approval, with what changed), and the open questions. Wait for an actual user reply. Record approval in `state.md`, set the gate's items to `reviewed`, and turn any answers into `S-USER` evidence and `questions.yaml` updates. Then run `python sumidashi/tools/validate.py sumidashi --stage N --baseline --approve ID,ID`: it records what the user approved (each item's content and the evidence it cites), so later changes to the evidence or to an approved item are traced to that item. Items approved for the first time are recorded without being named. `--approve` names the items the user approved again at this gate: those listed as needing review again (見直しが必要な項目) and those you had returned to `draft`; leave it out when there are none. Any other listed item keeps its old record and stays listed, whatever stage later runs cover, until the user approves it; the run names those it left waiting (見直し待ちのまま残した項目). If the user is absent, continue and list unreviewed stages in `state.md` (and record no baseline).

When a later stage exposes a flaw in an earlier one, fix the earlier file and rerun the validator for that stage. Never patch around it downstream.

### Open questions and the items that depend on them

When you design on an assumption or around an open question, list the model items that depend on it in that question's `affects` in `questions.yaml` (schema.md section 2). For a question marked `assumed`, `recommendation` states what the design proceeds on. When the answer arrives, revisit every item in `affects`, add the answer's `EV-USER-####` to its `refs`, and return changed items to `draft`; the validator lists the affected items that do not cite the answer yet.

### When the evidence changes

New or corrected evidence can arrive after a gate (sumidashi-intake, "Adding sources later"). Run the validator: with a baseline recorded, it lists the evidence added, corrected or removed since, the items that cite it, and the `reviewed` items among them. Revisit each listed item; if its meaning changes, return it to `draft`. Show the user the list at the next gate, and after their approval name those items in `--approve` when recording the baseline.

### 1. Overview

`purpose`, `background`, `problems` (`PR-##` from `pain` evidence), `goals` (`G-##`, each tied to problems, with a measurable `indicator` where evidence allows), `scope.in`, `scope.out`, `actors` (`AC-##`), `external_systems` (`XS-##`), `constraints`, `nfr_highlights`, `principles` (design decisions that bind later stages).

State `scope.out` explicitly. Unstated exclusions return later as scope creep.

### 2. Glossary

Resolve the term clusters from intake: choose one preferred term per concept, keep the others as `aliases`, and list words that must not be used for this meaning in `avoid`.

- Prefer the word the people on the floor already use over a textbook word.
- Where one word carries two meanings, make two entries with the same `term`, distinct `qualifier`s (「ロット（製造）」「ロット（購買）」) and, by stage 4, a `context` each. The qualifier is how readers and the site's auto-links tell them apart.
- `reading` in hiragana is required; it drives the 五十音 index and search.
- An alias may not be another entry's preferred term. The validator flags alias and avoid words in any name or description, except where they occur inside a longer preferred term (製造指図 does not trip the alias 指図).

### 3. Conceptual data model

Conceptual level only: business things and how they relate. No physical tables, surrogate keys or data types.

- Classify each entity as `resource` (things that persist: 品目, 設備, 取引先) or `event` (things that happen at a point in time: 受注, 製造指図, 検査). Events have `occurs_at` and a relationship to at least one resource. A candidate that is hard to classify is usually two entities, or a state of another entity.
- `name` equals its glossary term. List the business attributes under `attributes` (`key: true` for identifying ones), each with a one-sentence `description`; add `values` for code attributes (区分値) and an `example` where the format is not obvious. Attributes live here, not in the ontology, so that every property later traces to the conceptual model. Record `volume` (how many exist or occur) when evidence gives it.
- Where the business cares about status, list `states` and the `transitions` between them with what triggers each (`by`: a function, an event, or a short Japanese phrase). Evidence of kind `state` belongs here. States without transitions get a warning and no state diagram: the site will not guess which state follows which. Name the states that end the lifecycle in `terminal`; a state with no outgoing transition that is not listed there gets a warning and is drawn as undefined, not as final.
- Prefer recording a new event over updating an attribute in place when the business cares about history (状態変更, 数量訂正).
- Relationships read 「from は to を verb」. `optional.from: true` means a `from` instance may exist with no related `to`; `optional.to` is the reverse. Decide both sides; the ER diagram needs them.
- Resolve N:M with a named association entity when the association has its own attributes.
- As-is tables are evidence, not the answer. Do not copy legacy structure without asking whether the to-be business still needs it.

### 4. Domain model

`contexts` (`BC-##`), `context_map` (`CM-##`), `aggregates` (`AG-##`), `events` (`DE-###`), `policies` (`PL-##`), and `rules` (`BR-###`) where needed.

- Contexts: language models tend to cut contexts too fine. Start from where the language or the owning team changes; three to seven contexts fit most systems; merge contexts that cannot be explained separately in one sentence each. Every entity belongs to exactly one context. Shared concepts are referenced by ID, not duplicated.
- Aggregates: boundaries are the least reliable part of machine-drafted domain models, so mark each `review: required` until the user confirms it, and state the invariant that justifies the boundary. No invariant means no aggregate.
- Events: name in past or passive form; `raised_by` an aggregate, a flow step or a function; `consumers` are policies, contexts or external systems.
- Policies: 「〜されたら〜する」 reactions linking an event (`when`) to a following action (`action`: a function).
- Rules: when one judgement recurs (着手済みの製造指図は取り消せない、品質保留中のロットは出荷しない、承認前の発注は送らない), write it once in `rules` with a one-sentence `statement`, and cite its ID everywhere else instead of restating it: an aggregate's invariant (`{rule: BR-001}`), and in later stages a flow branch, a function's `rules` and an action type's `preconditions`. When it is about an entity's states, add `entity` and `forbids` (the state changes it rules out); the entity's `transitions` must not contain them. At the gate, list the rules with their statements so the user confirms each one once; a rule restated in several places gets confirmed several times, in slightly different words.

### 5. To-be business flows

One flow per business outcome, written as swimlane data. See schema.md for every field.

- Design the to-be, not a transcript of the as-is. Every flow names the goals it serves. If nothing in a flow changes, say so in `change_summary` instead of inventing change.
- Lanes are actors, external systems or `SYS` (the new system). Every step in an actor lane says `via: system | manual | paper`; this is how a reader sees which person steps use the system.
- `start` names the first step. Every step has `next`, or `end: true` if the flow ends there. Decisions branch with `{when, to}`.
- Link flows through events: when a flow starts because another flow raised an event, set `trigger_event`.
- When a decision depends on an entity's state (着手済みか、品質保留中か、出荷許可済みか、承認済みか), give each branch `state: {entity, in: [states]}` and, where a rule decides it, `rule: BR-xxx`; the step reads that entity. Give a step that changes the state `transition: {entity, to}`; it writes that entity. The validator follows each branch to the next state changes and names the rule and steps when a path breaks a rule, or makes a change the entity's `transitions` do not have.
- `new` and `changed` steps point to the pain evidence they resolve (`resolves`). `changed` and `kept` steps cite the as-is evidence they are compared with (`as_is_refs`); it must be `as-is` or `mixed` evidence, never `to-be`. For a renewal, this is the as-is baseline: without it, `kept` and `changed` are unverifiable claims.
- Keep a flow to roughly 7-15 steps; split by outcome when longer. Cover exception paths that evidence mentions (取消, 差戻し, 不良): a send-back is a `next` to an earlier step, and the site draws it as a loop. Every step must be able to reach an `end: true` step, so a send-back loop needs a branch that leaves it.
- Give each step a short `description` when the action alone does not say what happens (what is checked, what is decided, what is handed over), and the flow a `frequency`. These are what make the flow in the documents readable to the people who do the work.
- Put removed steps in `removed_steps` with the reason and their as-is evidence, so readers see what disappears.

### 6. Function list

Derive functions from flow steps, not from imagination: collect the steps that touch the system, merge those that are the same capability, then add supporting functions (マスタ保守, 権限, 連携, 帳票) that flows imply, with `supporting: true` and a reason. Screens and reports found in evidence are a cross-check: each should map to a function or be explained.

- A function's `steps` and the steps' `function` must agree in both directions.
- The function's `entities` CRUD map covers everything its steps read (R) or write (C or U).
- A `proposed` function names the goals it serves.
- Write `inputs`, `outputs` and `rules` (one business rule per sentence) wherever evidence or the flow gives them. A function list without them is a list of names; with them it is the start of a specification. A rule already in `domain.yaml` is cited by its ID (`rules: [BR-001]`), not written again.

### 7. Ontology and competency questions

A lightweight, property-graph ontology in the manner of object, link and action types. It is the operational view of the same model, so derive it; do not model a second time.

- Object types come from entities; each property names the entity `attribute` it comes from, or is a `reference` to another object type. A status property uses `from_states: true` so its values stay equal to the entity's states.
- Link types come from relationships and must match their direction and multiplicity (`cardinality`).
- Action types come from functions. Every function whose `entities` has C, U or D gets at least one action type; a function the system runs by itself gets `actors: []`. Take `effects` from that CRUD (C → `create`, U → `modify`, D → `delete`) instead of writing them by hand, and add only what the CRUD cannot tell: name, actors, parameters, preconditions (a business rule by its ID, `BR-001`) and the events raised. When one function has several actions (approve and send back), split its CRUD between them so that together they cover all of it.
- `api_name`: PascalCase for object types, camelCase for properties and actions, unique.
- Add taxonomy (`is_a`) only where evidence shows real subtypes.

Write `cq.yaml` before finalizing: 10-30 questions real users would ask of the data, taken from goals, pains, screens and reports in evidence. For each, write the `path` of object and link types that answers it, and an `answer`: the properties that hold the answer (`OT-xxx.プロパティ名`), the `filters` that narrow it (`{property, condition}`) and, where it helps the reviewer, the `expected` answer. A connected path only proves the objects can be reached; the answer properties prove the value itself is in the model (a question about 在庫数量 needs the property, not just the object type). A question with no path, or whose answer has no property to come from, is a hole in the model: fix the model, or set `answerable: false` with the `reason` and a `question_ref` to a new entry in `questions.yaml`. Unanswerable questions are valuable output, not failures to hide.

Some questions decide whether the design is acceptable: quantities and amounts, above all as of a point in time (引当可能な数量, 期末の残高), and lists that a business rule narrows (取り消す製造指図). Structure those fully and give them `cases`:

- In `answer`, say how the values combine (`aggregate`: `count`, `sum`, ...), the date or datetime property that dates the facts when the question is asked as of a time (`at`), the unit the answer is given per (`group_by`, e.g. 品目・所有者・保管場所・単位), and the `values` each filter keeps (良品, 未引当).
- Each case names a situation, the time it is asked at, the objects that exist (`given`) and the answer they must give (`expected`). Take the situations from the evidence or the user, and include the ones that make a naive model wrong: stock on quality hold, quantities already allocated, a movement after the time asked.
- The validator computes the answer from the objects when the question stays on one object type and every filter lists its values, and reports a mismatch as an error. A case it cannot compute is shown as 手で確かめる, with the reason: walk through it with the user at the gate. When a case needs a value the model lacks (品質区分, the history of allocations), the validator names the question and the missing properties; that is the design's gap to close, usually by recording dated events instead of a single current quantity.

Then read the cross-checks the validator prints, because each points at a different layer:

- A question with no path: the conceptual data model (or domain model) lacks something.
- An entity no function creates: a missing function or flow step, or data that comes from outside (say which, in `questions.yaml` or the overview's constraints).
- An object type no question reaches: a missing question, often for a goal, or a type nobody needs. Add the question (`basis: proposed` with a `rationale` when evidence does not ask it) or tell the user why the type stays.

## Validator

`sumidashi/tools/validate.py` (from this skill; Python with PyYAML). It prints one line per problem (`ERROR` or `WARN`, file, ID, message), exits 1 on errors, and writes `model/_report.yaml` for sumidashi-docs. schema.md section 6 lists every rule. It checks the types first (an ID written as a list, a step written as text, an empty element in `refs`) and reports each with file, item and field, so a malformed file never ends in a traceback.

- Errors are fixed, never suppressed.
- Warnings are triaged: fix them, or tell the user why they stand (a single-source item the user confirmed, an entity read only by a supporting function).
- If a rule is wrong for this project, say so to the user; change the skill's validator rather than a project copy, so the next project benefits.

## Finishing

Run the validator at the target stage (stage 7 for a whole design set) with zero errors. Update `state.md` with stage status, gate approvals and remaining open questions. Tell the user in Japanese, briefly: item counts per artifact, share of `grounded` / `inferred` / `proposed`, unanswerable competency questions, aggregates awaiting review, and open questions. When the target was below stage 7, say what the next stages would add. Then offer sumidashi-docs for the HTML site.
