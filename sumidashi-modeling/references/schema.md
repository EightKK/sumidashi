# Sumidashi schema

The single definition of every file under `sumidashi/`. `validate.py` (this skill) and `check_intake.py` (sumidashi-intake) implement exactly these rules; `build.py` (sumidashi-docs) reads them. When this file and a script disagree, the script is the bug.

Conventions:

- Keys, IDs and enum values are ASCII. Human-readable values are Japanese.
- **R** = required, **O** = optional, **C** = conditionally required (condition stated).
- `[X]` = list of X. `ID(P)` = an existing ID with prefix `P`.
- IDs, ID references, keys and enum values are strings; lists of IDs contain only non-empty strings. A value of the wrong type (a list where an ID belongs, text where a mapping belongs, `null` inside `refs`) is an error that names the file, the item and the field.
- Booleans (`optional.from`, `optional.to`, attribute `key`, step `end`, `supporting`, property `from_states`, `answerable`) are an unquoted `true` or `false`. `"false"` in quotes is a string, which every check and the site would read as true, so it is an error, as is a boolean key written with no value.
- A key may appear only once in a mapping. YAML keeps the last of two silently, so a key written twice is an error that names the file and the line.
- IDs are never reused and never renumbered. To drop an item, set `status: retired` and keep it.
- Quote any string in a flow-style list (`[...]`) that contains a comma, colon or `#`: `[製造指図は月に約1,200件発行される]` silently becomes two items, 「製造指図は月に約1」 and 「200件発行される」. Block-style lists (`- ...`) are safer for prose.

## Contents

1. ID formats
2. Intake files: `profile.yaml`, `sources/index.yaml`, `evidence/*.yaml`, `evidence/_index.yaml`, `questions.yaml`
3. Common model fields
4. Model files: overview, glossary, concepts, domain, flows, functions, ontology, cq, narrative
5. Stages and forward references
6. Validator rules (errors and warnings)

## 1. ID formats

| Prefix | Item | Regex | Owner stage |
|---|---|---|---|
| `S` | source | `^S-(\d{3,}\|USER)$` | intake |
| `EV` | evidence record | `^EV-(\d{3,}\|USER)-\d{4,}$` (middle part = source number) | intake |
| `Q` / `A` / `C` | question / assumption / conflict | `^[QAC]-\d{3,}$` | all |
| `PR` | problem | `^PR-\d{2,}$` | 1 |
| `G` | goal | `^G-\d{2,}$` | 1 |
| `AC` | actor | `^AC-\d{2,}$` | 1 |
| `XS` | external system | `^XS-\d{2,}$` | 1 |
| `T` | term | `^T-\d{3,}$` | 2 |
| `E` | entity | `^E-\d{3,}$` | 3 |
| `R` | relationship | `^R-\d{3,}$` | 3 |
| `BC` | bounded context | `^BC-\d{2,}$` | 4 |
| `CM` | context map relation | `^CM-\d{2,}$` | 4 |
| `AG` | aggregate | `^AG-\d{2,}$` | 4 |
| `DE` | domain event | `^DE-\d{3,}$` | 4 |
| `PL` | policy | `^PL-\d{2,}$` | 4 |
| `BR` | business rule | `^BR-\d{3,}$` | 4 |
| `BF` | business flow | `^BF-\d{2,}$` | 5 |
| step | flow step | `^BF-\d{2,}-S\d{2,}$` | 5 |
| `F` | function | `^F-\d{3,}$` | 6 |
| `OT` / `LT` / `AT` | object / link / action type | `^(OT\|LT\|AT)-\d{3,}$` | 7 |
| `CQ` | competency question | `^CQ-\d{3,}$` | 7 |

Evidence IDs carry their source number (`EV-007-0041` belongs to `S-007`), so parallel workers never collide and need no ID ranges. `S-USER` holds what the user said in the conversation and at gates.

## 2. Intake files

### `profile.yaml` — the project profile

Optional as a whole; when present it is a mapping, and the build and the checks read it as follows.

| Field | | Values / meaning |
|---|---|---|
| `system_name` | O | the system's name, shown in the header of every page (`システム` when missing) |
| `purpose_hint`, `scope_hint` | O | Japanese prose from the conversation |
| `stakeholders` | O | `[text]` |
| `depth` | O | `light` `standard` `full` |
| `style` | O | `dearu` (default) `desumasu`: the register the build's lint expects |
| `source_root` | O | the folder source paths start from, relative to `sumidashi/`; only when the workspace sits outside the project that holds the materials |

### `sources/index.yaml` — list of sources

| Field | | Values / meaning |
|---|---|---|
| `id` | R | `S-###` or `S-USER` |
| `path` | R | path relative to the project root: the folder that holds `sumidashi/`, or `source_root` in `profile.yaml` (relative to `sumidashi/`) when the workspace sits outside the project; `conversation` for `S-USER` |
| `kind` | R | `document` `spreadsheet` `slide` `code` `schema` `data` `requirement` `notes` `image` `diagram` `other` |
| `tense` | R | `as-is` `to-be` `mixed` `unknown` |
| `authority` | R | `high` `medium` `low` |
| `dated` | O | `YYYY-MM` or `YYYY-MM-DD`; omit when unknown, never guess |
| `summary` | R | one Japanese line |
| `status` | R | `pending` `extracted` `skipped` |
| `skip_reason` | C | required when `status: skipped` |
| `derived_from` | O | `ID(S)`: this source is mechanical output of another source |
| `version_of` | O | `ID(S)`: another version of the same document |
| `superseded_by` | O | `ID(S)`: a newer version exists; evidence from this source loses conflicts against it |
| `members` | O | `[path]` when one source groups many files (a code module, a folder of forms); each relative to the project root or to the source's `path` folder |
| `sensitivity` | O | `normal` (default) `restricted`: restricted sources are listed but their quotes are left out of the HTML; a `--share` build shows only their IDs. A source `derived_from` or `version_of` a restricted source is treated as restricted too (warning when it is not marked) |

An `extracted` source has at least one evidence record; a source with nothing worth recording is `skipped` with its reason.

### `sources/_fingerprints.yaml` — written by `check_intake.py --record`

Map `ID(S)` → `{sha256, files}` for every extracted source whose `path` (or `members`) is a local file or folder, relative to the project root. Later runs warn when a recorded file changed or disappeared. Not edited by hand.

### `sources/derived/<S-ID>/extract.yaml` and `changes.yaml` — written by `extract.py`

Mechanical extract of a DDL (`.sql`, `.ddl`) or Excel (`.xlsx`, `.xlsm`) source. Deterministic (no timestamps); not edited by hand.

| Field | Content |
|---|---|
| `source`, `file`, `sha256`, `dated` | the source, its file (relative to the project root), the file's SHA-256, the index entry's `dated` when present. A source with several supported files has `files: [{file, sha256, format}]` instead of `file`, `sha256` is taken over all of them, and item keys start with `<file name>::` |
| `extractor`, `format` | `extract.py <version>`; `ddl` or `spreadsheet` |
| `items` | list; each has a stable `key` (`table/<t>`, `column/<t>.<c>`, `primary_key/<t>`, `foreign_key/<t>.<name or columns>`, `unique/…`, `index/…`, `check/…`; `sheet/<name>`, `header/<sheet>/<row>`, `data/<sheet>/<row>`, `merged/<sheet>/<range>`, `defined_name/<name>`), a `locator` in the evidence style (`production.sql:40-71`, `シート『製造』!A1:F1`) and its content (`type`, `nullable`, `default`, `comment`, `columns`, `references`, `cells`, `rows`, `hidden`, `used_range`, `tsv` ...) |
| `unprocessed` | list of `{locator, reason}`: what was not read (procedures, triggers, views, data inserts, unknown statements, drawings, comments, pivot tables, macros, cells beyond the TSV cap) |

Spreadsheets also get `<sheet name>.tsv` per sheet in the same folder: first row the column letters, first column the row numbers, cached values (not formulas), empty rows left out.

When the file's SHA-256 differs from the one in an existing `extract.yaml`, the new extract replaces it and `changes.yaml` is written: `old_sha256`, `new_sha256`, the item keys with locators as `added`, `removed`, `changed` (`old_locator`, `new_locator`, `fields`) and `moved` (same content, new place), `cell_changes` (spreadsheet cells whose value changed, compared with the previous TSV), and `reread_evidence`: evidence records of that source (`id`, `locator`, `reason`, `item`) whose `locator` lies in a changed or removed item or on a changed cell. With an unchanged file nothing is rewritten.

### `evidence/S-###.yaml` — list of evidence records, one file per source

| Field | | Values / meaning |
|---|---|---|
| `id` | R | `EV-<source number>-####` |
| `source` | R | `ID(S)`, equal to the file's source |
| `locator` | R | `file:line`, page, slide, `sheet!cell`, `table.column`, or for `S-USER` the gate and date |
| `kind` | R | `term` `actor` `external-system` `entity` `attribute` `relationship` `state` `rule` `event` `task` `function` `screen` `report` `interface` `pain` `goal` `constraint` `nfr` `volume` `decision` |
| `statement` | R | one fact, Japanese |
| `quote` | O | short verbatim excerpt; never personal data or secrets |
| `tense` | R | `as-is` `to-be` `mixed` `unknown` |
| `confidence` | R | `grounded` (stated) `inferred` (reasonable reading) |

### `evidence/_index.yaml` — consolidation

Keys: `term_clusters` (`[{terms: [..], note, evidence: [EV]}]`), `entity_candidates`, `actor_candidates`, `flow_candidates`, `function_candidates`, `screen_candidates`, `report_candidates` (each `[{name, evidence: [EV], single_source: bool}]`), `pains`, `goals` (`[{group, evidence: [EV]}]`).

### `questions.yaml` — list of open items

| Field | | Values / meaning |
|---|---|---|
| `id` | R | prefix by type: `Q-` question, `A-` assumption, `C-` conflict |
| `type` | R | `question` `assumption` `conflict` (must match the prefix) |
| `topic` | R | short Japanese label |
| `detail` | R | Japanese |
| `evidence` | O | `[ID(EV)]` |
| `recommendation` | C | required for `conflict` and `assumption`, and for any item with `status: assumed`, where it is what the design proceeds on |
| `ask` | C | required for `question` and `conflict`: one question answerable in a sentence |
| `severity` | R | `blocking` `expected` |
| `status` | R | `open` `answered` `assumed` `closed` |
| `answer` | C | required when `answered`: the decision, Japanese |
| `answered_by` | C | required when `answered`: role or name as the user gave it |
| `answered_at` | C | required when `answered`: `YYYY-MM-DD` |
| `answer_evidence` | C | required when `answered`: `ID(EV)` in `S-USER`, so model items can cite the answer |
| `cq` | O | `ID(CQ)` when the item comes from an unanswerable competency question |
| `affects` | O | `[ID]` of model items (any prefix from `PR` to `CQ`, flow steps included) that depend on this item: designed on its recommendation, or waiting for its answer. Once `answered`, each of them is expected to cite `answer_evidence` (warning when one does not); an `assumed` item without `affects` is a warning from stage 3 |

## 3. Common model fields

Every model item (everything with an ID in section 4, except flow steps) carries:

| Field | | Meaning |
|---|---|---|
| `id` | R | see section 1 |
| `basis` | R | `grounded` (evidence states it) `inferred` (reading of evidence) `proposed` (design decision) |
| `refs` | C | `[ID(EV)]`; required and non-empty unless `basis: proposed`; empty elements (`null`, `""`) are errors and do not count |
| `rationale` | C | required when `basis: proposed`; one Japanese sentence |
| `status` | R | `draft` `reviewed` `retired` |

`reviewed` is set per item when the user approves the gate that covers its file. Items changed after approval go back to `draft`; once a baseline is recorded, the validator lists every `reviewed` item that differs from what was approved until it is approved again with `--baseline --approve` (see `model/_baseline.yaml`). `retired` items stay in the file and may not be referenced by non-retired items.

Flow steps carry `basis`/`refs`/`rationale` optionally; when omitted they inherit from the flow.

## 4. Model files

### `model/overview.yaml` (stage 1)

```yaml
purpose: ...            # R, Japanese prose
background: ...         # R
problems:               # R, [item] with common fields
  - {id: PR-01, statement: ..., basis: grounded, refs: [EV-003-0012], status: draft}
goals:                  # R
  - {id: G-01, statement: ..., indicator: ..., problems: [PR-01], basis: ..., refs: [...], status: draft}
scope: {in: [..], out: [..]}   # R, both lists non-empty
actors:                 # R
  - {id: AC-01, name: ..., role: ..., kind: person, ...common}   # kind: person | organization | system-role
external_systems:       # O
  - {id: XS-01, name: ..., exchanges: ..., direction: in, ...common}   # direction: in | out | both
constraints: [..]       # O, Japanese strings
nfr_highlights: [..]    # O
principles: [..]        # O
```

`indicator` is O; write it when evidence allows a measurable target.

### `model/glossary.yaml` (stage 2) — list

| Field | | |
|---|---|---|
| `term` | R | preferred word |
| `qualifier` | C | required when two entries share the same `term`; shown as 「term（qualifier）」 |
| `reading` | R | hiragana only (ー and ・ allowed) |
| `en` | O | English name for implementation |
| `aliases` | O | words people also use for this meaning |
| `avoid` | O | words that must not be used for this meaning |
| `definition` | R | one or two sentences ending in 。 |
| `context` | O | `ID(BC)`; required (by stage 4) when `qualifier` is set |
| `related` | O | `[ID(T)]` |

An alias may not equal another entry's `term`.

### `model/concepts.yaml` (stage 3)

```yaml
entities:
  - id: E-005
    name: 製造指図              # R, must equal glossary term (with qualifier if any)
    term: T-020                # R
    kind: event                # R: resource | event
    description: ...           # R
    attributes:                # R, at least one
      - {name: 指図番号, key: true, description: ..., example: WO-260412-007, term: T-021}   # all but name: O
      - {name: 状態, description: ..., values: [発行済, 着手, 完了, 取消]}   # values: O, code values (区分値)
      - {name: 発行日時}
    occurs_at: 発行日時         # C: required for event; must be an attribute name
    volume: 月に約1,200件        # O: how many exist or occur (規模)
    states: [発行済, 着手, 完了, 取消]   # O
    terminal: [完了, 取消]               # O: states that end the lifecycle; must be in states and have no outgoing transition
    transitions:               # O, expected with states; from/to must be in states; from: null = initial
      - {from: null, to: 発行済, by: F-015}   # by: ID(F) or ID(DE) or Japanese text
      # states without transitions: warning; the site lists the states and draws no state diagram
      # a state with no outgoing transition that is not in terminal: warning (a missing transition, or write it in terminal);
      # the site double-frames only the terminal states and draws such a dead end dashed, with a note
    basis: grounded
    refs: [...]
    status: draft
relationships:
  - id: R-011
    from: E-005
    to: E-001
    verb: 対象とする           # R, read as 「from は to を verb」
    cardinality: "N:1"        # R: 1:1 | 1:N | N:1 | N:M
    optional: {from: false, to: true}
    # optional.from: true = a `from` instance may exist with no related `to`
    # optional.to:   true = a `to` instance may exist with no related `from`
    basis: grounded
    refs: [...]
    status: draft
```

### `model/domain.yaml` (stage 4)

```yaml
contexts:
  - {id: BC-01, name: ..., responsibility: ..., classification: core, entities: [E-005], terms: [T-020], ...common}
context_map:
  - {id: CM-01, from: BC-01, to: BC-02, relation: customer-supplier, crossing: ..., ...common}
aggregates:
  - id: AG-01
    name: ...
    context: BC-01
    root: E-005
    members: [E-006]          # O; entities besides the root
    invariants:               # R, non-empty
      - {statement: ..., refs: [EV-...]}   # refs O when the aggregate is proposed
      - {rule: BR-001}                     # or a business rule, by ID
    review: required          # required | done
    ...common
events:
  - {id: DE-004, name: 製造指図が発行された, raised_by: AG-01, payload: [..], consumers: [PL-01, BC-02], ...common}
policies:
  - {id: PL-01, name: ..., when: DE-004, then: ..., action: F-020, context: BC-02, ...common}
rules:                        # O: business rules that several places apply
  - id: BR-001
    statement: 着手済みの製造指図は取り消せない。   # R, one sentence ending in 。
    entity: E-005             # C: required with forbids; the entity whose states the rule is about
    forbids:                  # O: state changes the rule rules out
      - {from: [着手, 完了], to: 取消}   # from: a state or a list; from and to must be in the entity's states
    context: BC-01            # O
    ...common
```

- `classification`: `core` `supporting` `generic`.
- `relation`: `customer-supplier` `conformist` `anticorruption-layer` `shared-kernel` `published-language` `partnership`.
- `raised_by`: `ID(AG)`, a flow step ID, or `ID(F)`. `consumers`: `[ID(PL) | ID(BC) | ID(XS)]`; the policies in it and the policies whose `when` is this event must be the same set (without `consumers`, the site derives the policies from `when`; the event table shows both, once each). `action`: `ID(F)` or `ID(AT)` (O).
- `rules`: a judgement that more than one place makes (取消できるか、品質保留中か、出荷許可済みか、承認済みか) is written once here and cited by ID, not restated: from an aggregate's `invariants` (`{rule: BR-xxx}`), a decision branch (`rule`), a function's `rules` and an action type's `preconditions`. Each card on the site lists those places. A transition in `forbids` must not be in the entity's `transitions` (the state model would allow what the rule forbids). A rule nothing cites is a warning.

### `model/flows.yaml` (stage 5) — list of flows

```yaml
- id: BF-03
  name: 製造指図の発行
  trigger: 受注が確定した          # R, Japanese
  trigger_event: DE-002           # O: the event that starts this flow (links flows)
  outcome: ...                    # R
  goals: [G-02]                   # R, non-empty
  frequency: 受注確定のつど（1日に約60件）   # O: how often the flow runs
  lanes: [AC-02, AC-05, SYS]      # R: ID(AC) | ID(XS) | SYS (= the new system)
  start: BF-03-S01                # R
  change_summary: ...             # O: say so here when nothing in the flow changes
  steps:
    - id: BF-03-S01
      lane: SYS
      type: system                # task | system | decision | event | wait
      action: 所要量を計算する
      description: ...            # O: one or two sentences on what happens in this step
      via: system                 # C: required on steps in an AC lane: system | manual | paper
      function: F-014             # C: required when type is system, lane is SYS, or via is system
      reads: [E-001]
      writes: [E-006]
      event: DE-003               # O: event raised or awaited (required for type: event)
      next: [BF-03-S02]           # C: required unless end: true
      end: false                  # O: true marks a final step (and then next is forbidden)
      change: new                 # R: new | changed | kept
      resolves: [EV-002-0033]     # O: pain evidence this step addresses
      as_is_refs: [EV-007-0041]   # C: expected for changed and kept (warning when missing); as-is or mixed evidence only
    - id: BF-03-S02
      lane: AC-02
      type: decision
      via: system
      function: F-016
      action: 所要量を確認する
      change: changed
      next:
        - {when: 在庫で充足する, to: BF-03-S05}
        - {when: 不足がある, to: BF-03-S03}
  removed_steps:                  # O
    - {action: ..., reason: ..., as_is_refs: [EV-...]}
  ...common
```

`next` is either a list of step IDs or a list of `{when, to}`; a `decision` step uses `{when, to}` with at least two branches. Every step is reachable from `start` and can reach a step with `end: true`; a send-back loop is fine as long as one of its branches leaves it. `as_is_refs` (of steps and of `removed_steps`) cite evidence whose `tense` is `as-is` or `mixed`: `to-be` is an error, `unknown` a warning.

Steps that branch on an entity's state and change it (from a flow 受注取消に伴う製造指図の取消):

```yaml
    - id: BF-04-S02
      type: decision
      action: 着手状況を確認する
      reads: [E-005]
      next:                       # state O: the entity is in one of these states on this branch; rule O: ID(BR)
        - {when: 未着手, to: BF-04-S03, state: {entity: E-005, in: [発行済]}}
        - {when: 着手済み, to: BF-04-S04, state: {entity: E-005, in: [着手]}, rule: BR-001}
    - id: BF-04-S03
      action: 製造指図を取り消す
      writes: [E-005]
      transition: {entity: E-005, to: 取消}   # O: the state this step moves the entity to; the entity must be in writes
```

A branch with `state` says which states of the entity lead down it; the step should read the entity (warning). From each such branch the validator follows `next` to the first steps with a `transition` of that entity, stopping early at a step whose own branches test the entity's state again. Every change from a branch state to the transition's `to` must be in the entity's `transitions` (once it has any), and no rule may forbid it; otherwise it is an error naming the branch, the step, and the rule with its statement. The same works for any state a flow branches on: 品質保留 of a lot, 出荷許可 of a shipment, 承認 of an order.

### `model/functions.yaml` (stage 6) — list

| Field | | |
|---|---|---|
| `name` | R | noun phrase |
| `category` | R | subsystem or context name, Japanese |
| `context` | R | `ID(BC)` |
| `type` | R | `screen` `batch` `report` `interface` `api` `other` |
| `summary` | R | sentence ending in 。 |
| `actors` | O | `[ID(AC)]` |
| `steps` | C | `[step ID]`; required non-empty unless `supporting: true` |
| `supporting` | O | true for functions flows imply but no step names (マスタ保守, 権限, 連携, 帳票) |
| `supporting_reason` | C | required when `supporting: true` |
| `entities` | O | map `ID(E)` → letters from `CRUD` |
| `external_systems` | O | `[ID(XS)]` |
| `goals` | C | `[ID(G)]`; required when `basis: proposed` |
| `inputs` | O | `[text]`: what the function takes (画面の入力項目、受け取るデータ) |
| `outputs` | O | `[text]`: what it produces (帳票、更新結果、送るデータ) |
| `rules` | O | `[text \| ID(BR)]`: business rules it applies, one sentence each ending in 。, or the ID of a rule in `domain.yaml` |
| `frequency` | O | how often it runs or is used |
| `priority` | R | `must` `should` `could` |
| `change` | R | `new` `changed` `kept` |
| `notes` | O | |

Consistency: every step that names a function appears in that function's `steps`, and vice versa. The function's `entities` covers every entity its steps read (R) or write (C or U).

### `model/ontology.yaml` (stage 7)

```yaml
object_types:
  - id: OT-005
    name: 製造指図
    api_name: WorkOrder           # R, PascalCase, unique
    entity: E-005                 # R
    title_property: 指図番号       # R, a property name
    is_a: OT-001                  # O, only with evidence of real subtypes
    properties:
      - {name: 指図番号, api_name: workOrderNo, type: string, attribute: 指図番号}
      - {name: 状態, api_name: status, type: enum, values: [発行済, 着手, 完了, 取消], from_states: true}
      - {name: 品目, api_name: item, type: reference, target: OT-001}
    ...common
link_types:
  - {id: LT-011, name: 対象とする, inverse_name: 指図される, from: OT-005, to: OT-001, cardinality: "N:1", relationship: R-011, ...common}
action_types:
  - id: AT-007
    name: 製造指図を発行する
    api_name: issueWorkOrder      # R, camelCase, unique
    function: F-015               # R
    actors: [AC-02]
    parameters: [品目, 指図数量, 納期]
    preconditions: [..]           # O: [text | ID(BR)]
    effects: [{create: OT-005}, {raise: DE-004}]   # keys: create | modify | delete | raise
    ...common
```

- Property `type`: `string` `number` `date` `datetime` `boolean` `enum` `reference`. `values` required for `enum`; `target` (`ID(OT)`) required for `reference`.
- Property `api_name`: camelCase, unique within the object type.
- `attribute` (O) names the entity attribute the property comes from. Properties without `attribute` (other than `reference`) produce a warning: attributes belong in `concepts.yaml`.
- `from_states: true` requires `values` to equal the entity's `states` exactly.
- A link type's `from`/`to` object types must be the object types of the relationship's `from`/`to` entities, and its `cardinality` must equal the relationship's.

### `model/cq.yaml` (stage 7) — list

```yaml
- id: CQ-004
  question: あるロットを消費した製造指図はどれか
  goals: [G-03]
  path: [OT-009, LT-021, OT-005]   # alternating OT, LT, OT, ...; empty when unanswerable
  answerable: true
  answer:                          # expected when answerable (warning when missing)
    properties: [OT-005.指図番号]   # R in answer: the properties that hold the answer, OT-xxx.<property name or api_name>
    aggregate: list                # O: list (default) | count | sum | min | max | avg; sum, min, max and avg take exactly one number property
    at: OT-005.発行日時             # O: a date or datetime property that dates the facts: the question is asked as of a time,
                                   #    and only objects whose value is at or before that time count
    group_by: [OT-005.品目]         # O: the unit the answer is given per (one answer per 品目)
    filters:                       # O: conditions that narrow the objects
      - {property: OT-009.ロット番号, condition: 調べたいロットの番号}
      - {property: OT-005.状態, condition: 着手前のもの, values: [発行済]}   # values O: the values the property must take
    expected: 製造指図が1件         # O: what a right answer looks like, in words
  cases:                           # O: acceptance examples, for the questions that decide whether the design is right
    - name: 発行済1件と着手1件       # R
      at: 2026-04-01T09:00          # C: required when answer.at is set; a date, or a date and time
      given:                        # the objects that exist: each of an object type on the path
        - {type: OT-005, values: {指図番号: WO-1, 状態: 発行済, 発行日時: 2026-03-31T10:00}}
      expected: [WO-1]              # R: a number for count, sum, min, max, avg; for list, the title_property values
  reason: ...                      # C: required when answerable is false
  question_ref: Q-031              # C: required when answerable is false
  ...common
```

A path is connected when each link type joins the object types on either side of it (either direction). Every property the question uses (`properties`, `at`, `group_by`, `filters`, and the keys of each case's `given` values) belongs to an object type on the path and exists in that type's `properties`; so a question is answerable only when the value itself is in the model, not just the object that would hold it. A missing one is reported once per question, with every missing property: 「CQ-012 に答えられない: OT-005 にプロパティ「品質区分」がない」.

Values in filter `values` and in `given` match the property's `type`: an `enum` value is one of its `values`, a `number` is a number, a `date` is `YYYY-MM-DD`, a `datetime` is `YYYY-MM-DDTHH:MM` (seconds and an offset or `Z` optional; a time with an offset is compared in UTC, one without as written), a `boolean` is `true` or `false`. A case's `at` may be either; a date alone means its 0:00. Dates YAML reads as date objects are kept as the ISO text they were written as.

The validator computes a case's answer when the question is simple enough: every filter has `values`; the answer properties, filters, `at`, `group_by` and every `given` object are of one object type (no link is followed); the aggregate is a number, or `list` with the type's `title_property` among the answer properties. It keeps the objects whose `at` value is at or before the case's `at` and whose filter properties take one of the filter `values`, groups them by `group_by`, and aggregates. When the data form one group (or there is no `group_by`), the result is compared with `expected` (numbers numerically, lists as sets): a mismatch is an error 「期待値 80、与えたデータからは 120」. Otherwise the case is not computed, with the reason, and the site shows it as 手で確かめる. Each case's result (`pass`, `fail` or `not_evaluated` with `reason`, the computed answer and `expected`) is written to `_report.yaml` under `cq_cases`.

### `model/narrative.yaml` (docs) — prose only

`pages: {index: .., actors: .., changes: .., glossary: .., data-model: .., domain-model: .., ontology: .., flows: .., functions: .., traceability: .., issues: .., sources: ..}`: one lead paragraph per page, shown under the page title. Background, purpose and principles live in `overview.yaml` only; do not repeat them here.

Optional, and read at every stage. The file is a mapping, `pages` a mapping and each paragraph a string; any other shape is an error. A page name the site does not have is a warning, since its paragraph would never be shown.

### `model/_report.yaml` — written by the validator (and by `build.py`, which runs it)

`stage`, `errors`, `warnings` (list of strings), `counts` (per artifact), `basis` (counts), `status` (counts), `unanswerable_cq` ([ID]), `aggregates_review_required` ([ID]), `evidence_changes` (empty, or: `added`, `changed`, `removed` [ID(EV)] since the last `--baseline`, `sources_added_to` [ID(S)], `affected` and `affected_by_source` [ID] of items citing changed evidence or evidence of a source that gained records; `rereview` [ID] of the `reviewed` items that changed since their approval, flow steps counted as their flow; `rereview_detail` {ID: what changed}: `evidence` [ID(EV)] cited and since corrected or removed, `fields` [top-level keys whose value changed, citations included], `steps` [ID of the flow's steps changed, added or removed], `sources` [ID(S)] of cited sources that gained records, only for an item with no approval record).

### `model/_baseline.yaml` — written by `validate.py --baseline`

What the user approved. Recorded after the user's approval at a gate, and only when the validation has no errors. Every run compares the model with it and fills `evidence_changes`. Not edited by hand.

- `evidence`: every `ID(EV)` mapped to a short hash of its `source`, `locator`, `kind`, `statement`, `quote`, `tense` and `confidence`. Replaced at every `--baseline`; `added`, `changed`, `removed`, `affected` and `affected_by_source` compare with it, so they show what changed since the last gate.
- `items`: one approval record per approved model item: `file`, `fields` (a hash per top-level key except `id` and `status`; for a flow, `steps` holds the order of its step IDs), `steps` (flows only: a hash per step; steps are approved with their flow) and `evidence` (the hash of each evidence record the item cites, its steps included). A `reviewed` item that differs from its record is in `rereview` until it is recorded again; one without a record is compared with `evidence` instead.

`--baseline` records each `reviewed` item that has no record yet (first approval) and leaves existing records alone, so a run at any stage keeps every notice. `--approve ID,...` (only with `--baseline`) records the named items again, once the user has approved them again; each must exist at the run's stage, be `reviewed` and be an item (a flow, not one of its steps), or the run is an error and records nothing. Records of `draft` and `retired` items are kept, so approving one again shows what changed since its last approval. The record of an item that disappeared from a file the run read is dropped (a warning says so first: IDs are retired, not deleted). A file without `items`, written by an older validator, is compared by `evidence` alone as before, with one warning; the next `--baseline` records every `reviewed` item against the evidence as that file had it, so the changes it showed stay listed until approved.

## 5. Stages and forward references

| Stage | File | Gate (standard) | Gate (light) |
|---|---|---|---|
| 1 | overview | 1 | 1 |
| 2 | glossary | 1 | 1 |
| 3 | concepts | 2 | 1 |
| 4 | domain | 2 | 1 |
| 5 | flows | 3 | 2 |
| 6 | functions | 3 | 2 |
| 7 | ontology, cq | 4 | 2 |

`validate.py --stage N` checks files up to stage N. A reference to an ID whose owner stage is greater than N is a warning ("forward reference"), not an error; at stage 7 every reference must resolve. Checks that need a later file (entity in exactly one context, function on every system step) start at the stage that owns that file.

## 6. Validator rules

Errors (exit 1):

- YAML parse failure; key written twice in one mapping; empty model file; value of the wrong type (see Conventions), a quoted `"false"` included; duplicate ID anywhere; ID not matching its regex; missing required or conditionally required field; value outside its enum. These cover `profile.yaml`, `model/narrative.yaml` and the intake files as well: a source without `id` or with `kind`, `tense`, `status` or `sensitivity` outside its enum; an evidence record without `id`, `source`, `locator` or `statement`, with `kind`, `tense` or `confidence` outside its enum, or with a `source` other than its file's; an evidence file named after no source. The sets are the ones `check_intake.py` uses, so `build.py`, which runs only this validator, refuses evidence the intake check would reject.
- Reference to an ID that does not exist, or to a `retired` item from a live item.
- `basis` other than `proposed` with empty `refs` (empty elements do not count); `proposed` without `rationale`.
- Glossary: `reading` not hiragana; same `term` twice without distinct `qualifier`s; alias equal to another entry's term.
- Entity `name` differs from its term; `event` without `occurs_at` in its attributes or without a relationship to a `resource`; transition state not in `states`; `terminal` state not in `states` or with an outgoing transition; a policy listed in an event's `consumers` whose `when` is another event; an event with `consumers` that omits a policy whose `when` is that event.
- Entity in zero or several contexts (from stage 4); aggregate without invariants.
- Rules: rule without `statement`, or one not ending in 。; invariant with neither `statement` nor `rule`; `forbids` without `entity`, or naming a state not in the entity's `states`; a forbidden transition that the entity's `transitions` has; an unknown `ID(BR)` in an invariant, a branch `rule`, a function's `rules` or an action type's `preconditions`; branch `state` whose entity is unknown or whose `in` is not in its `states`; step `transition` whose `to` is not in the entity's `states` or whose entity is not in the step's `writes`; a path from a branch `state` to a `transition` that a rule forbids or that the entity's `transitions` lack (see `flows.yaml`).
- Flow: `start` missing; step lane not in `lanes`; `next` target outside the flow; step unreachable from `start`; no step with `end: true`; step that cannot reach any `end: true` step; step with neither `next` nor `end: true`; step with both; decision with fewer than two branches; AC-lane step without `via`; system step without `function` (from stage 6); `as_is_refs` citing `to-be` evidence.
- Function: no steps and not `supporting`; `supporting` without reason; `steps` and step `function` disagree; `entities` missing an entity its steps read or write; `proposed` without `goals`. Warning: an entity that no function creates (C).
- Ontology: object type without `entity`; link type without `relationship` or not matching its direction or `cardinality`; `api_name` format or uniqueness; enum without `values`; reference without `target`; `from_states` values differ from entity states; competency question path not connected; `answer` without `properties`, or with a property that is not `OT-xxx.name`, whose object type is not on the path or that the type does not have; a filter without `property` and `condition`; `answerable: false` without `reason` and `question_ref`. Warnings: a write in a function's CRUD (C, U, D) missing from the effects of its action types; a function that writes but has no action type; an effect the function's CRUD does not have; an object type that no answerable question's path reaches; an answerable question without `answer`.
- Competency question cases: a question that uses a property the model does not have, in `properties`, `at`, `group_by`, `filters` or a case's `given` (one line per question, listing them all: 「CQ-012 に答えられない: OT-005 にプロパティ「品質区分」がない」); `aggregate` outside its enum, or `sum`/`min`/`max`/`avg` without exactly one `number` property; `at` on a property that is not `date` or `datetime`; filter `values` not a non-empty list, or a value that does not match the property's type (an `enum` value outside its `values`); `cases` without `answer`; a case without `name` or `expected`, or without `at` when `answer.at` is set, or with an `at` that is no date; a `given` object without `type`, of a type not on the path, or with a value that does not match its property's type; `expected` that is not a number for `count`, `sum`, `min`, `max`, `avg`, or not a value or a list of values for `list`; a computed answer that differs from `expected` (「期待値 80、与えたデータからは 120」). Each message names the question and the case. Warnings: a `given` object that leaves out a property used by `filters`, `at` or `group_by` (the case does not test that condition); a case `at` without `answer.at`.
- Questions: `answered` without `answer`, `answered_by`, `answered_at`, `answer_evidence`; `assumed` without `recommendation`; `affects` naming an item that does not exist.

Warnings (printed, exit 0):

- Forward references (see section 5).
- Rules: a rule no invariant, branch, function or action type cites (from stage 4); a branch `state` on an entity the step does not read. Rule statements are checked for `aliases` and `avoid` words like other text.
- Orphans: term referenced by nothing and appearing in no name or description; entity in no flow step; goal served by no flow; actor in no lane; object type for no entity (entity without object type at stage 7).
- An `aliases` or `avoid` word in any name, description, action or summary, except where it occurs inside a preferred term (longest match wins).
- Entity with no relationships; context with one entity; flow over 15 steps.
- `changed`/`new` step without `resolves`; `changed`/`kept` step without `as_is_refs`.
- Item whose `refs` rest on a single original source (sources linked by `derived_from` or `version_of` count as one).
- `grounded` item whose `refs` are all `confidence: inferred` evidence (a flow step without its own `basis` counts as its flow's): add evidence that states it, or set `basis: inferred`.
- Property without `attribute`; aggregate with `review: required`; entity with `states` but no `transitions`; entity with transitions whose state has no outgoing transition and is not in `terminal`, or appears in no transition; `as_is_refs` citing evidence of `unknown` tense.
- Questions (from stage 3): `assumed` item without `affects`; `answered` item whose `affects` include items that do not cite its `answer_evidence`.
- Changes since `model/_baseline.yaml`: the evidence added, corrected or removed since the last `--baseline`, the items that cite it and the items citing a source that gained records; the `reviewed` items that differ from their own approval record (cited evidence corrected or removed, fields or flow steps edited), each with what changed, until `--approve` records them again; approved items gone from their file; a baseline in the older format without `items`.
