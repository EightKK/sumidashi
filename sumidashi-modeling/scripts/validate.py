#!/usr/bin/env python3
"""Validate the sumidashi model against references/schema.md.

Usage: python validate.py [SUMIDASHI_DIR] [--stage N] [--quiet] [--baseline [--approve ID,...]]

Prints one line per problem: LEVEL file: ID: message
Writes SUMIDASHI_DIR/model/_report.yaml. Exit code 1 when there are errors.
--baseline: when there are no errors, also record in model/_baseline.yaml what the user approved
  (run it when the user approves a gate): the evidence, and for each reviewed item without a record
  yet its content and the evidence it cites. An item keeps its record until --approve names it.
  Later runs list the evidence added, corrected or removed since, the items that cite it, and the
  reviewed items that changed since their own record, with what changed.
--approve ID,...: with --baseline, record these reviewed items again (the user approved them again).
Requires PyYAML only. build.py (sumidashi-docs) imports this file and runs Validator itself.
"""
import argparse
import hashlib
import json
import re
import sys
import traceback
from collections import Counter, defaultdict
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

VERSION = "2.3.0"

ID_PATTERNS = [
    ("STEP", r"^BF-\d{2,}-S\d{2,}$"),
    ("EV", r"^EV-(\d{3,}|USER)-\d{4,}$"),
    ("S", r"^S-(\d{3,}|USER)$"),
    ("Q", r"^Q-\d{3,}$"), ("A", r"^A-\d{3,}$"), ("C", r"^C-\d{3,}$"),
    ("PR", r"^PR-\d{2,}$"), ("G", r"^G-\d{2,}$"), ("AC", r"^AC-\d{2,}$"),
    ("XS", r"^XS-\d{2,}$"), ("T", r"^T-\d{3,}$"), ("E", r"^E-\d{3,}$"),
    ("R", r"^R-\d{3,}$"), ("BC", r"^BC-\d{2,}$"), ("CM", r"^CM-\d{2,}$"),
    ("AG", r"^AG-\d{2,}$"), ("DE", r"^DE-\d{3,}$"), ("PL", r"^PL-\d{2,}$"), ("BR", r"^BR-\d{3,}$"),
    ("BF", r"^BF-\d{2,}$"), ("F", r"^F-\d{3,}$"), ("OT", r"^OT-\d{3,}$"),
    ("LT", r"^LT-\d{3,}$"), ("AT", r"^AT-\d{3,}$"), ("CQ", r"^CQ-\d{3,}$"),
]
ID_RE = [(p, re.compile(r)) for p, r in ID_PATTERNS]
OWNER_STAGE = {
    "S": 0, "EV": 0, "Q": 0, "A": 0, "C": 0,
    "PR": 1, "G": 1, "AC": 1, "XS": 1, "T": 2, "E": 3, "R": 3,
    "BC": 4, "CM": 4, "AG": 4, "DE": 4, "PL": 4, "BR": 4, "BF": 5, "STEP": 5,
    "F": 6, "OT": 7, "LT": 7, "AT": 7, "CQ": 7,
}
STAGE_FILES = [
    (1, "overview.yaml"), (2, "glossary.yaml"), (3, "concepts.yaml"),
    (4, "domain.yaml"), (5, "flows.yaml"), (6, "functions.yaml"),
    (7, "ontology.yaml"), (7, "cq.yaml"),
]
BASIS = {"grounded", "inferred", "proposed"}
STATUS = {"draft", "reviewed", "retired"}
HIRAGANA = re.compile(r"^[ぁ-ゟー・]+$")
PASCAL = re.compile(r"^[A-Z][A-Za-z0-9]*$")
CAMEL = re.compile(r"^[a-z][A-Za-z0-9]*$")
MODEL_PREFIXES = {p for p, st in OWNER_STAGE.items() if st >= 1}
EV_FIELDS = ("source", "locator", "kind", "statement", "quote", "tense", "confidence")
# Intake enums, checked here too so that build.py (which runs only this validator) refuses evidence that
# check_intake.py (sumidashi-intake) would reject. Keep these sets identical to the ones in check_intake.py.
SRC_KIND = {"document", "spreadsheet", "slide", "code", "schema", "data", "requirement",
            "notes", "image", "diagram", "other"}
SRC_STATUS = {"pending", "extracted", "skipped"}
SENSITIVITY = {"normal", "restricted"}
TENSE = {"as-is", "to-be", "mixed", "unknown"}
EV_KIND = {"term", "actor", "external-system", "entity", "attribute", "relationship", "state",
           "rule", "event", "task", "function", "screen", "report", "interface", "pain", "goal",
           "constraint", "nfr", "volume", "decision"}
CONFIDENCE = {"grounded", "inferred"}
EV_REQUIRED = ("source", "locator", "statement")   # kind, tense and confidence: required through their enums
# profile.yaml (written by sumidashi-intake)
STYLE = {"dearu", "desumasu"}
DEPTH = {"light", "standard", "full"}
# model/narrative.yaml: the pages of the site that can have a lead paragraph
NARRATIVE_PAGES = ("index", "actors", "changes", "glossary", "data-model", "domain-model", "ontology", "flows",
                   "functions", "traceability", "issues", "sources")

# The types every file must have where a wrong type would mislead or stop the checks: mappings,
# lists of mappings, IDs and keys ("str"), lists of IDs ("strs") and true/false ("bool": a quoted
# "false" is a string, and a string is true wherever it is tested). Each file is checked against
# this first; a part of the wrong type is reported once, with file, item and field, and left out,
# so the rules after it never see an unexpected type. Prose fields are not listed: they are only read.
# build.py renders what these checks returned, so every field it relies on must be listed here.
# cq.yaml `answerable` is not listed: check_cq requires it to be true or false.
ITEM = {"id": "str", "refs": "strs", "basis": "str", "status": "str"}
SHAPES = {
    "sources": [{"id": "str", "path": "str", "tense": "str", "derived_from": "str", "version_of": "str",
                 "superseded_by": "str", "sensitivity": "str"}],
    "evidence": [{"id": "str", "source": "str", "kind": "str", "tense": "str", "confidence": "str"}],
    "questions": [{"id": "str", "type": "str", "severity": "str", "status": "str", "evidence": "strs",
                   "answer_evidence": "str", "cq": "str", "affects": "strs"}],
    "overview.yaml": {"scope": {}, "problems": [ITEM], "goals": [dict(ITEM, problems="strs")],
                      "actors": [dict(ITEM, kind="str")], "external_systems": [dict(ITEM, direction="str")]},
    "glossary.yaml": [dict(ITEM, term="str", qualifier="str", reading="str", aliases="strs", avoid="strs",
                           related="strs", context="str")],
    "concepts.yaml": {"entities": [dict(ITEM, term="str", kind="str", occurs_at="str", states="strs", terminal="strs",
                                        attributes=[{"name": "str", "term": "str", "key": "bool"}],
                                        transitions=[{"from": "str", "to": "str", "by": "str"}])],
                      "relationships": [dict(ITEM, cardinality="str", **{"from": "str", "to": "str"},
                                             optional={"from": "bool", "to": "bool"})]},
    "domain.yaml": {"contexts": [dict(ITEM, classification="str", entities="strs", terms="strs")],
                    "context_map": [dict(ITEM, relation="str", **{"from": "str", "to": "str"})],
                    "aggregates": [dict(ITEM, context="str", root="str", members="strs", review="str",
                                        invariants=[{"refs": "strs", "rule": "str"}])],
                    "events": [dict(ITEM, raised_by="str", consumers="strs")],
                    "policies": [dict(ITEM, when="str", action="str", context="str")],
                    "rules": [dict(ITEM, entity="str", context="str", forbids=[{"from": "strs", "to": "str"}])]},
    "flows.yaml": [dict(ITEM, goals="strs", trigger_event="str", lanes="strs", start="str",
                        steps=[dict(ITEM, lane="str", type="str", via="str", change="str", function="str", event="str",
                                    reads="strs", writes="strs", resolves="strs", as_is_refs="strs", next="next",
                                    end="bool", transition={"entity": "str", "to": "str"})],
                        removed_steps=[{"as_is_refs": "strs", "refs": "strs"}])],
    "functions.yaml": [dict(ITEM, context="str", type="str", priority="str", change="str", actors="strs", steps="strs",
                            external_systems="strs", goals="strs", supporting="bool")],
    "ontology.yaml": {"object_types": [dict(ITEM, api_name="str", entity="str", title_property="str", is_a="str",
                                            properties=[{"name": "str", "api_name": "str", "type": "str",
                                                         "attribute": "str", "target": "str", "from_states": "bool"}])],
                      "link_types": [dict(ITEM, cardinality="str", relationship="str", **{"from": "str", "to": "str"})],
                      "action_types": [dict(ITEM, api_name="str", function="str", actors="strs", effects="effects")]},
    # filter values, case at and expected may be numbers or dates: check_cq checks them against the property types
    "cq.yaml": [dict(ITEM, goals="strs", path="strs", question_ref="str",
                     answer={"properties": "strs", "aggregate": "str", "at": "str", "group_by": "strs",
                             "filters": [{"property": "str"}]},
                     cases=[{"name": "str", "given": [{"type": "str", "values": {}}]}])],
    "profile.yaml": {"system_name": "str", "depth": "str", "style": "str", "source_root": "str"},
    "narrative.yaml": {"pages": {p: "str" for p in NARRATIVE_PAGES}},
}


def short(v, n=40):
    s = str(v)
    return s if len(s) <= n else s[:n] + "…"


def walk_strings(o, skip_steps=False):
    """Every string inside o (keys of mappings included): the IDs an item mentions."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "id" or (skip_steps and k == "steps" and isinstance(v, list) and v and isinstance(v[0], dict)):
                continue
            if isinstance(k, str):
                yield k
            yield from walk_strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk_strings(v)
    elif isinstance(o, str):
        yield o


def ev_source(ev_id):
    m = re.match(r"^EV-(\d{3,}|USER)-", ev_id or "")
    return f"S-{m.group(1)}" if m else None


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def fingerprint(record):
    """A short hash of what an evidence record says, to notice corrections later."""
    return digest({k: record.get(k) for k in EV_FIELDS})


def content_hash(value):
    """A short hash of any YAML value, whatever the order of its mapping keys, to notice edits later."""
    def canon(o):
        if isinstance(o, dict):
            return {str(k): canon(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [canon(v) for v in o]
        return o
    return digest(canon(value))


NOT_MODEL = ("source", "evidence", "question", "step")   # kinds that are not approved as model items


def prefix_of(value):
    if not isinstance(value, str):
        return None
    for p, rx in ID_RE:
        if rx.match(value):
            return p
    return None


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


class UniqueKeyLoader(yaml.SafeLoader):
    """yaml.safe_load that also notes every key written twice in one mapping, where safe_load
    silently keeps the last value. check_intake.py (sumidashi-intake) has a copy: keep the two the same."""

    def __init__(self, stream):
        super().__init__(stream)
        self.duplicates = []   # (key, line) of each repeated key

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if isinstance(key_node, yaml.ScalarNode) and key_node.tag != "tag:yaml.org,2002:merge":
                key = self.construct_object(key_node)
                if key in seen:
                    self.duplicates.append((key, key_node.start_mark.line + 1))
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_unique(fh):
    """Parse one YAML document: (data, [(key, line) of the keys written twice])."""
    loader = UniqueKeyLoader(fh)
    try:
        return loader.get_single_data(), loader.duplicates
    finally:
        loader.dispose()


class Validator:
    def __init__(self, root: Path, stage: int):
        self.root = root
        self.stage = stage
        self.errors = []
        self.warnings = []
        self.items = {}       # id -> dict(item=..., kind=..., file=...)
        self.data = {}        # file name -> parsed yaml
        self.sources = {}
        self.evidence = {}
        self.questions = []
        self.texts = []       # (file, id, field, text) for wording checks
        self._forward = defaultdict(list)   # file -> IDs referenced before their stage
        self._flow_summaries = []           # (flow id, steps without resolves, steps without as_is_refs)
        self.evidence_changes = {}          # filled by compare_baseline() when model/_baseline.yaml exists

    # ---------- reporting ----------
    def err(self, f, i, msg):
        self.errors.append(f"ERROR {f}: {i or '-'}: {msg}")

    def warn(self, f, i, msg):
        self.warnings.append(f"WARN  {f}: {i or '-'}: {msg}")

    # ---------- loading ----------
    def load_yaml(self, path: Path, label: str):
        try:
            with path.open(encoding="utf-8") as fh:
                data, dups = load_unique(fh)
        except yaml.YAMLError as e:
            self.err(label, None, f"YAML を解析できない: {str(e).splitlines()[0]}")
            return None
        except OSError as e:
            self.err(label, None, f"読めない: {e}")
            return None
        for key, line in dups:
            self.err(label, None, f"キー「{short(key)}」が重複している（{line} 行目）")
        return data

    def register(self, iid, kind, label, item):
        p = prefix_of(iid)
        if p is None:
            self.err(label, iid, "ID の形式が不正")
            return False
        if iid in self.items:
            self.err(label, iid, f"ID が重複している（{self.items[iid]['file']} にもある）")
            return False
        self.items[iid] = {"item": item, "kind": kind, "file": label, "prefix": p}
        return True

    def shape(self, label, owner, where, value, spec):
        """Check a loaded value against its SHAPES entry and return it with the wrong parts left out."""
        here = where or "ファイル全体"
        if spec == "bool":   # checked before the null test below: a key written with no value is not false
            if isinstance(value, bool):
                return value
            shown = "空" if value is None else short(value)
            self.err(label, owner, f"{here}: 「{shown}」は true か false で書く" + ("（引用符で囲まない）" if isinstance(value, str) else ""))
            return None
        if value is None:
            return None
        if spec == "str":
            if isinstance(value, str):
                return value
            self.err(label, owner, f"{here}: 「{short(value)}」は文字列で書く")
            return None
        if spec == "strs":
            if isinstance(value, str):
                return value   # a single ID; refs() reports it where a list is required
            if not isinstance(value, list):
                self.err(label, owner, f"{here}: リストで書く")
                return None
            out = []
            for v in value:
                if isinstance(v, str) and v.strip():
                    out.append(v)
                elif v is None or isinstance(v, str):
                    self.err(label, owner, f"{here}: 空の要素がある")
                else:
                    self.err(label, owner, f"{here}: 要素「{short(v)}」は ID の文字列で書く")
            return out
        if spec == "next":
            out = []
            for n in as_list(value):
                if isinstance(n, str) and n.strip():
                    out.append(n)
                elif isinstance(n, dict):
                    if n.get("to") is not None and not isinstance(n.get("to"), str):
                        self.err(label, owner, f"{here}.to: 「{short(n['to'])}」は手順 ID の文字列で書く")
                        n = {**n, "to": None}
                    out.append(n)
                else:
                    self.err(label, owner, f"{here}: 「{short(n)}」は手順 ID か {{when, to}} で書く")
            return out
        if spec == "effects":
            if not isinstance(value, list):
                self.err(label, owner, f"{here}: リストで書く")
                return None
            out = []
            for e in value:
                if isinstance(e, dict) and any(not isinstance(v, str) for v in e.values()):
                    self.err(label, owner, f"{here}: 「{short(e)}」の値は ID の文字列で書く")
                    continue
                out.append(e)   # any other shape is reported by check_ontology
            return out
        if isinstance(spec, list):   # list of mappings
            if isinstance(value, dict):
                self.err(label, owner, f"{here}: リストで書く（各要素を「- 」で始める）")
                value = [value]
            elif not isinstance(value, list):
                self.err(label, owner, f"{here}: リストで書く")
                return None
            out = []
            for v in value:
                if isinstance(v, dict):
                    out.append(self.shape(label, owner, where, v, spec[0]))
                else:
                    self.err(label, owner, f"{here}: 各要素はマッピング（キー: 値）で書く: 「{short(v)}」")
            return out
        if not isinstance(value, dict):
            self.err(label, owner, f"{here}: マッピング（キー: 値）で書く")
            return None
        oid = value["id"] if isinstance(value.get("id"), str) else owner
        out = dict(value)
        for k, sub in spec.items():
            if k in out:
                out[k] = self.shape(label, oid, f"{where}.{k}" if where else k, out[k], sub)
        return out

    def load_optional(self, name, label):
        """profile.yaml or model/narrative.yaml: optional, but type-checked like the rest when present."""
        p = self.root / label
        if p.exists():
            self.data[name] = self.shape(label, None, "", self.load_yaml(p, label), SHAPES[name])
        return self.data.get(name)

    def load_intake(self):
        prof = self.load_optional("profile.yaml", "profile.yaml")
        if isinstance(prof, dict):
            self.enum("profile.yaml", None, prof, "style", STYLE, required=False)
            self.enum("profile.yaml", None, prof, "depth", DEPTH, required=False)
        src = self.root / "sources" / "index.yaml"
        if src.exists():
            label = "sources/index.yaml"
            for s in as_list(self.shape(label, None, "", self.load_yaml(src, label), SHAPES["sources"])):
                if not s.get("id"):
                    self.err(label, None, "id のない要素がある")
                    continue
                self.sources[s["id"]] = s
                self.register(s["id"], "source", label, s)
                # the same values check_intake.py accepts (the rest of its source checks stay there)
                for f, allowed in (("kind", SRC_KIND), ("tense", TENSE), ("status", SRC_STATUS)):
                    self.enum(label, s["id"], s, f, allowed)
                self.enum(label, s["id"], s, "sensitivity", SENSITIVITY, required=False)
        else:
            self.warn("sources/index.yaml", None, "ファイルがない（sumidashi-intake 未実施）")
        evdir = self.root / "evidence"
        if evdir.exists():
            for p in sorted(evdir.glob("*.yaml")):
                if p.name.startswith("_"):
                    continue
                label = f"evidence/{p.name}"
                if src.exists() and p.stem not in self.sources:
                    self.err(label, None, f"ファイル名 {p.stem} に対応するソースがない")
                for r in as_list(self.shape(label, None, "", self.load_yaml(p, label), SHAPES["evidence"])):
                    if not r.get("id"):
                        self.err(label, None, "id のない記録がある")
                        continue
                    eid = r["id"]
                    self.evidence[eid] = r
                    self.register(eid, "evidence", label, r)
                    # the record checks of check_intake.py, so that the build refuses what the intake check rejects
                    self.require(label, eid, r, EV_REQUIRED)
                    for f, allowed in (("kind", EV_KIND), ("tense", TENSE), ("confidence", CONFIDENCE)):
                        self.enum(label, eid, r, f, allowed)
                    if r.get("source") and r["source"] != p.stem:
                        self.err(label, eid, f"source が {r['source']} だがファイルは {p.stem}")
        q = self.root / "questions.yaml"
        if q.exists():
            label = "questions.yaml"
            self.questions = as_list(self.shape(label, None, "", self.load_yaml(q, label), SHAPES["questions"]))
            for x in self.questions:
                if x.get("id"):
                    self.register(x["id"], "question", label, x)

    def load_model(self):
        mdir = self.root / "model"
        for st, name in STAGE_FILES:
            p = mdir / name
            if st > self.stage:
                continue   # later stages are neither checked nor used as reference targets
            label = f"model/{name}"
            if not p.exists():
                self.err(label, None, f"ステージ{st}のファイルがない")
                continue
            n_err = len(self.errors)
            d = self.load_yaml(p, label)
            if d is None and len(self.errors) == n_err:
                self.err(label, None, f"ステージ{st}のファイルが空")
            self.data[name] = self.shape(label, None, "", d, SHAPES[name])
        narr = self.load_optional("narrative.yaml", "model/narrative.yaml")   # lead paragraphs of the site, any stage
        pages = narr.get("pages") if isinstance(narr, dict) else None
        if isinstance(pages, dict):
            unknown = [str(k) for k in pages if k not in NARRATIVE_PAGES]
            if unknown:
                self.warn("model/narrative.yaml", None, f"pages にサイトにないページ名がある: {', '.join(unknown)}"
                                                       f"（使えるのは {', '.join(NARRATIVE_PAGES)}）")

    # ---------- generic checks ----------
    def ref(self, label, owner, field, value, allowed, retired_ok=False):
        """Check one reference. allowed: set of prefixes."""
        if value is None:
            return False
        p = prefix_of(value)
        if p is None or p not in allowed:
            self.err(label, owner, f"{field}: 「{value}」は {'/'.join(sorted(allowed))} の ID ではない")
            return False
        if value in self.items:
            target = self.items[value]["item"]
            if (not retired_ok and isinstance(target, dict) and target.get("status") == "retired"
                    and self.items.get(owner, {}).get("item", {}).get("status") != "retired"):
                self.err(label, owner, f"{field}: 廃止（retired）済みの {value} を参照している")
            return True
        if OWNER_STAGE.get(p, 0) > self.stage:
            self._forward[label].append(value)   # summarised per file at the end of run()
        else:
            self.err(label, owner, f"{field}: {value} が存在しない")
        return False

    def refs(self, label, owner, field, values, allowed):
        if values is not None and not isinstance(values, list):
            self.err(label, owner, f"{field}: リストで書く")
            return
        for v in as_list(values):
            self.ref(label, owner, field, v, allowed)

    def require(self, label, iid, item, fields):
        for f in fields:
            v = item.get(f)
            if v is None or v == "" or v == []:
                self.err(label, iid, f"必須項目 {f} がない")

    def enum(self, label, iid, item, field, allowed, required=True):
        v = item.get(field)
        if v is None:
            if required:
                self.err(label, iid, f"必須項目 {field} がない")
            return
        if not isinstance(v, str) or v not in allowed:
            self.err(label, iid, f"{field}: 「{v}」は {' | '.join(sorted(allowed))} のいずれでもない")

    def common(self, label, item, kind):
        iid = item.get("id")
        if not iid:
            self.err(label, None, f"{kind} に id がない: {str(item)[:60]}")
            return None
        self.register(iid, kind, label, item)
        self.enum(label, iid, item, "basis", BASIS)
        self.enum(label, iid, item, "status", STATUS)
        refs = item.get("refs")
        if item.get("basis") in ("grounded", "inferred") and not refs:
            self.err(label, iid, f"basis が {item.get('basis')} なのに refs が空")
        if item.get("basis") == "proposed" and not item.get("rationale"):
            self.err(label, iid, "basis: proposed には rationale が必要")
        return iid

    def text(self, label, iid, field, value):
        if isinstance(value, str) and value.strip():
            self.texts.append((label, iid, field, value))

    # ---------- intake-level checks used by the model ----------
    def check_questions(self):
        label = "questions.yaml"
        types = {"Q": "question", "A": "assumption", "C": "conflict"}
        for q in self.questions:
            iid = q.get("id")
            p = prefix_of(iid)
            if p not in types:
                self.err(label, iid, "ID は Q-/A-/C- のいずれかで始める")
                continue
            if q.get("type") != types[p]:
                self.err(label, iid, f"type は {types[p]}（ID の接頭辞と一致させる）")
            self.enum(label, iid, q, "severity", {"blocking", "expected"})
            self.enum(label, iid, q, "status", {"open", "answered", "assumed", "closed"})
            self.require(label, iid, q, ["topic", "detail"])
            if p in ("Q", "C"):
                self.require(label, iid, q, ["ask"])
            if p in ("A", "C") or q.get("status") == "assumed":
                # for an assumed item, the recommendation is what the design proceeds on
                self.require(label, iid, q, ["recommendation"])
            self.refs(label, iid, "evidence", q.get("evidence"), {"EV"})
            self.refs(label, iid, "affects", q.get("affects"), MODEL_PREFIXES)
            if q.get("status") == "answered":
                self.require(label, iid, q, ["answer", "answered_by", "answered_at", "answer_evidence"])
                if q.get("answer_evidence"):
                    if self.ref(label, iid, "answer_evidence", q["answer_evidence"], {"EV"}):
                        if not str(q["answer_evidence"]).startswith("EV-USER-"):
                            self.err(label, iid, "answer_evidence は S-USER の記録（EV-USER-####）にする")
            if q.get("cq"):
                self.ref(label, iid, "cq", q["cq"], {"CQ"})

    def check_question_links(self):
        """Questions point at the design items that depend on them, so an answer shows what to revisit."""
        label = "questions.yaml"
        if self.stage < 3:
            return
        no_affects = [q.get("id") for q in self.questions if q.get("status") == "assumed" and not q.get("affects")]
        if no_affects:
            self.warn(label, None, f"仮定で進めている事項のうち affects（その仮定に依存する設計項目）がないもの {len(no_affects)} 件: "
                                   f"{', '.join(map(str, no_affects))}（回答が来たときに見直す項目を書いておく）")
        for q in self.questions:
            ans = q.get("answer_evidence")
            if q.get("status") != "answered" or not ans:
                continue
            todo = [a for a in as_list(q.get("affects")) if a in self.items and ans not in set(self.cites(a))]
            if todo:
                self.warn(label, q.get("id"), f"回答 {ans} を引いていない affects の項目 {len(todo)} 件: {', '.join(todo)}"
                                              f"（回答に合わせて見直し、refs に {ans} を加える）")

    def cites(self, iid):
        """The evidence IDs an item mentions anywhere (refs, as_is_refs, resolves, invariants, ...)."""
        meta = self.items.get(iid) or {}
        return [s for s in walk_strings(meta.get("item"), skip_steps=meta.get("kind") == "flow") if prefix_of(s) == "EV"]

    # ---------- stage 1 ----------
    def check_overview(self):
        d = self.data.get("overview.yaml")
        if d is None:
            return
        label = "model/overview.yaml"
        if not isinstance(d, dict):
            self.err(label, None, "マッピング（キー: 値）で書く")
            return
        self.require(label, None, d, ["purpose", "background", "problems", "goals", "scope", "actors"])
        for k in ("purpose", "background"):
            self.text(label, None, k, d.get(k))
        scope = d.get("scope") or {}
        if not scope.get("in"):
            self.err(label, None, "scope.in が空")
        if not scope.get("out"):
            self.err(label, None, "scope.out が空（対象外を明記する）")
        # `[月に約1,200件]` in YAML flow style silently becomes two items: "月に約1" and "200件".
        string_lists = {"scope.in": scope.get("in"), "scope.out": scope.get("out")}
        for k in ("constraints", "nfr_highlights", "principles"):
            string_lists[k] = d.get(k)
        for k, vals in string_lists.items():
            for v in as_list(vals):
                self.text(label, None, k, v)
            vals = [v for v in as_list(vals) if isinstance(v, (str, int))]
            for a, b in zip(vals, vals[1:]):
                if re.search(r"\d$", str(a)) and re.match(r"\d{3}(?!\d)", str(b)):
                    self.warn(label, None, f"{k}: 「{a}」「{b}」は数字のカンマで分割された可能性がある（文字列を引用符で囲む）")
        for pr in as_list(d.get("problems")):
            iid = self.common(label, pr, "problem")
            self.require(label, iid, pr, ["statement"])
            self.text(label, iid, "statement", pr.get("statement"))
        for g in as_list(d.get("goals")):
            iid = self.common(label, g, "goal")
            self.require(label, iid, g, ["statement"])
            self.text(label, iid, "statement", g.get("statement"))
        for a in as_list(d.get("actors")):
            iid = self.common(label, a, "actor")
            self.require(label, iid, a, ["name", "role"])
            self.enum(label, iid, a, "kind", {"person", "organization", "system-role"})
            self.text(label, iid, "name", a.get("name"))
        for x in as_list(d.get("external_systems")):
            iid = self.common(label, x, "external-system")
            self.require(label, iid, x, ["name", "exchanges"])
            self.enum(label, iid, x, "direction", {"in", "out", "both"})
            self.text(label, iid, "name", x.get("name"))

    def check_overview_refs(self):
        d = self.data.get("overview.yaml")
        if not isinstance(d, dict):
            return
        label = "model/overview.yaml"
        for g in as_list(d.get("goals")):
            self.refs(label, g.get("id"), "problems", g.get("problems"), {"PR"})

    # ---------- stage 2 ----------
    def check_glossary(self):
        d = self.data.get("glossary.yaml")
        if d is None:
            return
        label = "model/glossary.yaml"
        by_term = defaultdict(list)
        for t in as_list(d):
            iid = self.common(label, t, "term")
            self.require(label, iid, t, ["term", "reading", "definition"])
            if t.get("reading") and not HIRAGANA.match(str(t["reading"])):
                self.err(label, iid, f"reading「{t['reading']}」はひらがなで書く")
            if t.get("definition") and not str(t["definition"]).rstrip().endswith("。"):
                self.err(label, iid, "definition は「。」で終わる文にする")
            self.text(label, iid, "definition", t.get("definition"))
            if t.get("term"):
                by_term[t["term"]].append(t)
        for term, ts in by_term.items():
            if len(ts) > 1:
                quals = [x.get("qualifier") for x in ts]
                if any(not q for q in quals) or len(set(quals)) != len(quals):
                    self.err(label, ts[0].get("id"), f"用語「{term}」が複数あるのに qualifier で区別していない")
        terms = set(by_term)
        for t in as_list(d):
            for a in as_list(t.get("aliases")):
                if a in terms and a != t.get("term"):
                    self.err(label, t.get("id"), f"別名「{a}」が別の用語の見出し語と同じ")

    def check_glossary_refs(self):
        label = "model/glossary.yaml"
        for t in as_list(self.data.get("glossary.yaml")):
            iid = t.get("id")
            self.refs(label, iid, "related", t.get("related"), {"T"})
            if t.get("context"):
                self.ref(label, iid, "context", t["context"], {"BC"})
            elif t.get("qualifier") and self.stage >= 4:
                self.err(label, iid, "qualifier がある用語には context が必要")

    def term_label(self, tid):
        t = self.items.get(tid, {}).get("item") or {}
        if not t:
            return None
        return f"{t.get('term')}（{t['qualifier']}）" if t.get("qualifier") else t.get("term")

    # ---------- stage 3 ----------
    def check_concepts(self):
        d = self.data.get("concepts.yaml")
        if d is None:
            return
        label = "model/concepts.yaml"
        if not isinstance(d, dict):
            self.err(label, None, "entities と relationships のマッピングで書く")
            return
        for e in as_list(d.get("entities")):
            iid = self.common(label, e, "entity")
            self.require(label, iid, e, ["name", "term", "description", "attributes"])
            self.enum(label, iid, e, "kind", {"resource", "event"})
            self.text(label, iid, "name", e.get("name"))
            self.text(label, iid, "description", e.get("description"))
            attrs = [a.get("name") for a in as_list(e.get("attributes")) if isinstance(a, dict)]
            for a in as_list(e.get("attributes")):
                if isinstance(a, dict):
                    self.text(label, iid, "attributes.description", a.get("description"))
                    if a.get("values") is not None and not isinstance(a.get("values"), list):
                        self.err(label, iid, f"属性「{a.get('name')}」の values はリストで書く")
            if len(attrs) != len(as_list(e.get("attributes"))):
                self.err(label, iid, "attributes の各要素は {name: ...} で書く")
            if e.get("kind") == "event":
                if not e.get("occurs_at"):
                    self.err(label, iid, "event には occurs_at が必要")
                elif e["occurs_at"] not in attrs:
                    self.err(label, iid, f"occurs_at「{e['occurs_at']}」が attributes にない")
            states = as_list(e.get("states"))
            if len(states) > 1 and not e.get("transitions"):
                self.warn(label, iid, "states があるのに transitions がない（状態図を描けず、状態の一覧だけを出す）")
            for tr in as_list(e.get("transitions")):
                for k in ("from", "to"):
                    v = tr.get(k)
                    if v is None and k == "from":
                        continue
                    if v not in states:
                        self.err(label, iid, f"transitions の {k}「{v}」が states にない")
            self.check_terminal(label, iid, e, states)
        for r in as_list(d.get("relationships")):
            iid = self.common(label, r, "relationship")
            self.require(label, iid, r, ["from", "to", "verb"])
            self.enum(label, iid, r, "cardinality", {"1:1", "1:N", "N:1", "N:M"})
            opt = r.get("optional")
            if not isinstance(opt, dict) or set(opt) != {"from", "to"}:
                self.err(label, iid, "optional は {from: bool, to: bool} で書く")

    def check_terminal(self, label, iid, e, states):
        """terminal names the states that end the lifecycle; a dead end that is not listed is a gap in the transitions."""
        terminal = as_list(e.get("terminal"))
        trs = [t for t in as_list(e.get("transitions")) if isinstance(t, dict)]
        leaving = {t.get("from") for t in trs if t.get("from") is not None and t.get("to") != t.get("from")}
        for t in terminal:
            if t not in states:
                self.err(label, iid, f"terminal「{t}」が states にない")
            elif t in leaving:
                self.err(label, iid, f"terminal「{t}」から出る transitions がある（終端は遷移元にならない）")
        if not trs:
            return
        dead = [s for s in states if s not in leaving and s not in terminal]
        if dead:
            self.warn(label, iid, "遷移先が未定義の状態: " + "、".join(map(str, dead)) + "（終端なら terminal に書く）")
        used = {t.get("from") for t in trs} | {t.get("to") for t in trs}
        lone = [s for s in states if s not in used]
        if lone:
            self.warn(label, iid, "どの遷移にも現れない状態: " + "、".join(map(str, lone)))

    def check_concepts_refs(self):
        d = self.data.get("concepts.yaml")
        if not isinstance(d, dict):
            return
        label = "model/concepts.yaml"
        ents = {e.get("id"): e for e in as_list(d.get("entities"))}
        rels = as_list(d.get("relationships"))
        for e in ents.values():
            iid = e.get("id")
            if self.ref(label, iid, "term", e.get("term"), {"T"}):
                tl = self.term_label(e["term"])
                if tl and e.get("name") != tl:
                    self.err(label, iid, f"name「{e.get('name')}」が用語集の見出し語「{tl}」と一致しない")
            for a in as_list(e.get("attributes")):
                if isinstance(a, dict) and a.get("term"):
                    self.ref(label, iid, "attributes.term", a["term"], {"T"})
            for tr in as_list(e.get("transitions")):
                by = tr.get("by")
                if prefix_of(by) in ("F", "DE"):
                    self.ref(label, iid, "transitions.by", by, {"F", "DE"})
        for r in rels:
            self.ref(label, r.get("id"), "from", r.get("from"), {"E"})
            self.ref(label, r.get("id"), "to", r.get("to"), {"E"})
        for e in ents.values():
            mine = [r for r in rels if e.get("id") in (r.get("from"), r.get("to"))]
            if not mine:
                self.warn(label, e.get("id"), "関連が1つもない")
            if e.get("kind") == "event":
                others = [r.get("to") if r.get("from") == e.get("id") else r.get("from") for r in mine]
                if not any(ents.get(o, {}).get("kind") == "resource" for o in others):
                    self.err(label, e.get("id"), "event がどの resource とも関連していない")

    # ---------- stage 4 ----------
    def check_domain(self):
        d = self.data.get("domain.yaml")
        if d is None:
            return
        label = "model/domain.yaml"
        if not isinstance(d, dict):
            self.err(label, None, "マッピングで書く")
            return
        self.require(label, None, d, ["contexts"])
        for c in as_list(d.get("contexts")):
            iid = self.common(label, c, "context")
            self.require(label, iid, c, ["name", "responsibility", "entities"])
            self.enum(label, iid, c, "classification", {"core", "supporting", "generic"})
            self.text(label, iid, "responsibility", c.get("responsibility"))
        for m in as_list(d.get("context_map")):
            iid = self.common(label, m, "context-map")
            self.require(label, iid, m, ["from", "to", "crossing"])
            self.enum(label, iid, m, "relation", {"customer-supplier", "conformist", "anticorruption-layer",
                                                  "shared-kernel", "published-language", "partnership"})
        for a in as_list(d.get("aggregates")):
            iid = self.common(label, a, "aggregate")
            self.require(label, iid, a, ["name", "context", "root"])
            self.enum(label, iid, a, "review", {"required", "done"})
            if not a.get("invariants"):
                self.err(label, iid, "不変条件（invariants）のない集約は作らない")
            for inv in as_list(a.get("invariants")):
                if not isinstance(inv, dict) or not (inv.get("statement") or inv.get("rule")):
                    self.err(label, iid, "invariants の各要素は {statement, refs} か {rule: BR-xxx} で書く")
                elif inv.get("statement"):
                    self.text(label, iid, "invariant", inv["statement"])
            if a.get("review") == "required":
                self.warn(label, iid, "集約の境界がレビュー待ち")
        for e in as_list(d.get("events")):
            iid = self.common(label, e, "domain-event")
            self.require(label, iid, e, ["name", "raised_by"])
            self.text(label, iid, "name", e.get("name"))
        for p in as_list(d.get("policies")):
            iid = self.common(label, p, "policy")
            self.require(label, iid, p, ["name", "when", "then"])
            self.text(label, iid, "then", p.get("then"))
        for r in as_list(d.get("rules")):
            iid = self.common(label, r, "rule")
            self.require(label, iid, r, ["statement"])
            if r.get("statement") and not str(r["statement"]).rstrip().endswith("。"):
                self.err(label, iid, "statement は「。」で終わる1文にする")
            self.text(label, iid, "statement", r.get("statement"))
            if r.get("forbids") and not r.get("entity"):
                self.err(label, iid, "forbids を書くなら entity（どのエンティティの状態遷移か）が必要")
            for fb in as_list(r.get("forbids")):
                if not fb.get("from") or not fb.get("to"):
                    self.err(label, iid, "forbids の各要素は {from: 状態（またはそのリスト）, to: 状態} で書く")

    def check_domain_refs(self):
        d = self.data.get("domain.yaml")
        if not isinstance(d, dict):
            return
        label = "model/domain.yaml"
        owner = defaultdict(list)
        for c in as_list(d.get("contexts")):
            self.refs(label, c.get("id"), "entities", c.get("entities"), {"E"})
            self.refs(label, c.get("id"), "terms", c.get("terms"), {"T"})
            for e in as_list(c.get("entities")):
                owner[e].append(c.get("id"))
        concepts = self.data.get("concepts.yaml") or {}
        for e in as_list(concepts.get("entities") if isinstance(concepts, dict) else []):
            n = len(owner.get(e.get("id"), []))
            if n != 1:
                self.err("model/concepts.yaml", e.get("id"),
                         f"エンティティはちょうど1つのコンテキストに属する（現在 {n} 個）")
        for c in as_list(d.get("contexts")):
            if len(as_list(c.get("entities"))) == 1:
                self.warn(label, c.get("id"), "エンティティが1つしかないコンテキスト")
        for m in as_list(d.get("context_map")):
            self.ref(label, m.get("id"), "from", m.get("from"), {"BC"})
            self.ref(label, m.get("id"), "to", m.get("to"), {"BC"})
        for a in as_list(d.get("aggregates")):
            iid = a.get("id")
            self.ref(label, iid, "context", a.get("context"), {"BC"})
            self.ref(label, iid, "root", a.get("root"), {"E"})
            self.refs(label, iid, "members", a.get("members"), {"E"})
            for inv in as_list(a.get("invariants")):
                if isinstance(inv, dict):
                    self.refs(label, iid, "invariants.refs", inv.get("refs"), {"EV"})
                    if inv.get("rule"):
                        self.ref(label, iid, "invariants.rule", inv["rule"], {"BR"})
            for e in [a.get("root")] + as_list(a.get("members")):
                if e in owner and a.get("context") not in owner[e]:
                    self.warn(label, iid, f"{e} は集約のコンテキスト {a.get('context')} に属していない")
        for e in as_list(d.get("events")):
            iid = e.get("id")
            self.ref(label, iid, "raised_by", e.get("raised_by"), {"AG", "STEP", "F"})
            self.refs(label, iid, "consumers", e.get("consumers"), {"PL", "BC", "XS"})
        pol_when = {p.get("id"): p.get("when") for p in as_list(d.get("policies"))}
        for e in as_list(d.get("events")):
            # consumers and policies[].when describe the same wiring: they must agree
            cons = e.get("consumers")
            if not isinstance(cons, list) or not cons:
                continue
            iid = e.get("id")
            for c in cons:
                if prefix_of(c) == "PL" and c in pol_when and pol_when[c] != iid:
                    self.err(label, iid, f"consumers の {c} は when が {pol_when[c]} で、このイベントではない")
            for pid, w in pol_when.items():
                if w == iid and pid not in cons:
                    self.err(label, iid, f"ポリシー {pid} の when がこのイベントなのに consumers にない")
        for p in as_list(d.get("policies")):
            iid = p.get("id")
            self.ref(label, iid, "when", p.get("when"), {"DE"})
            if p.get("action"):
                self.ref(label, iid, "action", p["action"], {"F", "AT"})
            if p.get("context"):
                self.ref(label, iid, "context", p["context"], {"BC"})
        self.check_rules_refs()

    # ---------- business rules (stage 4; flows, functions and action types refer to them) ----------
    def entity_states(self):
        """E-xxx -> (states, {(from, to)} of its transitions), from concepts.yaml."""
        c = self.data.get("concepts.yaml")
        out = {}
        for e in as_list(c.get("entities") if isinstance(c, dict) else []):
            if e.get("id"):
                trs = {(t.get("from"), t.get("to")) for t in as_list(e.get("transitions")) if isinstance(t, dict)}
                out[e["id"]] = (as_list(e.get("states")), trs)
        return out

    @staticmethod
    def is_rule_ref(v):
        """An entry of a function's rules or an action type's preconditions that names a rule instead of stating one."""
        return isinstance(v, str) and re.fullmatch(r"BR-\S+", v.strip()) is not None

    def check_rules_refs(self):
        """A rule's forbidden transitions name states of its entity, and the state model does not allow them."""
        d = self.data.get("domain.yaml")
        label = "model/domain.yaml"
        ents = self.entity_states()
        for r in as_list(d.get("rules") if isinstance(d, dict) else []):
            iid, eid = r.get("id"), r.get("entity")
            if r.get("context"):
                self.ref(label, iid, "context", r["context"], {"BC"})
            if not eid or not self.ref(label, iid, "entity", eid, {"E"}) or eid not in ents:
                continue
            states, trs = ents[eid]
            for fb in as_list(r.get("forbids")):
                froms, to = as_list(fb.get("from")), fb.get("to")
                bad = [s for s in froms + [to] if s is not None and s not in states]
                if bad:
                    self.err(label, iid, f"forbids の「{'、'.join(map(str, bad))}」が {eid} の states にない")
                    continue
                allowed = [f"{s}→{to}" for s in froms if (s, to) in trs]
                if allowed:
                    self.err(label, iid, f"禁じている {'、'.join(allowed)} が {eid} の transitions にある（状態遷移がルールに反する）")

    def check_rule_use(self):
        """A rule that nothing references is a sentence, not a rule: say where it applies."""
        d = self.data.get("domain.yaml")
        if not isinstance(d, dict):
            return
        used = set()
        for a in as_list(d.get("aggregates")):
            used.update(inv.get("rule") for inv in as_list(a.get("invariants")) if isinstance(inv, dict))
        for fl in as_list(self.data.get("flows.yaml")):
            for s in as_list(fl.get("steps")):
                used.update(n.get("rule") for n in as_list(s.get("next")) if isinstance(n, dict) and isinstance(n.get("rule"), str))
        for f in as_list(self.data.get("functions.yaml")):
            used.update(v.strip() for v in as_list(f.get("rules")) if self.is_rule_ref(v))
        onto = self.data.get("ontology.yaml")
        for a in as_list(onto.get("action_types") if isinstance(onto, dict) else []):
            used.update(v.strip() for v in as_list(a.get("preconditions")) if self.is_rule_ref(v))
        for r in as_list(d.get("rules")):
            if r.get("id") and r["id"] not in used and r.get("status") != "retired":
                self.warn("model/domain.yaml", r["id"], "どこにも適用されていないルール（集約の invariants、業務フローの分岐の rule、"
                                                       "機能の rules、アクション型の preconditions から ID で参照する）")

    # ---------- stage 5 ----------
    def check_flows(self):
        d = self.data.get("flows.yaml")
        if d is None:
            return
        label = "model/flows.yaml"
        for fl in as_list(d):
            iid = self.common(label, fl, "flow")
            self.require(label, iid, fl, ["name", "trigger", "outcome", "goals", "lanes", "start", "steps"])
            self.text(label, iid, "name", fl.get("name"))
            steps = as_list(fl.get("steps"))
            if len(steps) > 15:
                self.warn(label, iid, f"手順が {len(steps)} 個ある（15 を超えたら成果ごとに分割する）")
            for s in steps:
                sid = s.get("id")
                if not sid:
                    self.err(label, iid, "id のない手順がある")
                    continue
                if not sid.startswith(f"{iid}-S"):
                    self.err(label, sid, f"手順 ID は {iid}-Snn の形にする")
                self.register(sid, "step", label, s)
                self.require(label, sid, s, ["lane", "action"])
                self.enum(label, sid, s, "type", {"task", "system", "decision", "event", "wait"})
                self.enum(label, sid, s, "change", {"new", "changed", "kept"})
                if s.get("basis"):
                    self.enum(label, sid, s, "basis", BASIS)
                self.text(label, sid, "action", s.get("action"))
                self.text(label, sid, "description", s.get("description"))
            for r in as_list(fl.get("removed_steps")):
                if not isinstance(r, dict) or not r.get("action") or not r.get("reason"):
                    self.err(label, iid, "removed_steps の各要素には action と reason が必要")

    def check_flows_refs(self):
        label = "model/flows.yaml"
        ents = self.entity_states()
        for fl in as_list(self.data.get("flows.yaml")):
            iid = fl.get("id")
            self.refs(label, iid, "goals", fl.get("goals"), {"G"})
            if fl.get("trigger_event"):
                self.ref(label, iid, "trigger_event", fl["trigger_event"], {"DE"})
            lanes = as_list(fl.get("lanes"))
            for ln in lanes:
                if ln != "SYS":
                    self.ref(label, iid, "lanes", ln, {"AC", "XS"})
            steps = {s.get("id"): s for s in as_list(fl.get("steps")) if s.get("id")}
            if fl.get("start") and fl["start"] not in steps:
                self.err(label, iid, f"start「{fl['start']}」がこのフローの手順にない")
            edges = defaultdict(list)
            no_resolves, no_asis = [], []
            self._flow_summaries.append((iid, no_resolves, no_asis))
            for sid, s in steps.items():
                if s.get("lane") not in lanes:
                    self.err(label, sid, f"lane「{s.get('lane')}」が lanes にない")
                lane_p = prefix_of(s.get("lane"))
                if lane_p == "AC" and s.get("via") not in ("system", "manual", "paper"):
                    self.err(label, sid, "人のレーンの手順には via（system | manual | paper）が必要")
                needs_fn = s.get("type") == "system" or s.get("lane") == "SYS" or s.get("via") == "system"
                if s.get("function"):
                    self.ref(label, sid, "function", s["function"], {"F"})
                elif needs_fn and self.stage >= 6:
                    self.err(label, sid, "システムを使う手順なのに function がない")
                self.refs(label, sid, "reads", s.get("reads"), {"E"})
                self.refs(label, sid, "writes", s.get("writes"), {"E"})
                self.refs(label, sid, "resolves", s.get("resolves"), {"EV"})
                self.refs(label, sid, "as_is_refs", s.get("as_is_refs"), {"EV"})
                self.as_is_tense(label, sid, s.get("as_is_refs"))
                self.refs(label, sid, "refs", s.get("refs"), {"EV"})
                if s.get("event"):
                    self.ref(label, sid, "event", s["event"], {"DE"})
                elif s.get("type") == "event":
                    self.err(label, sid, "type: event の手順には event（DE）が必要")
                self.check_step_states(label, sid, s, ents)
                if s.get("change") in ("new", "changed") and not s.get("resolves"):
                    no_resolves.append(sid.split("-")[-1])
                if s.get("change") in ("changed", "kept") and not s.get("as_is_refs"):
                    no_asis.append(sid.split("-")[-1])
                nxt = s.get("next")
                if s.get("end") and nxt:
                    self.err(label, sid, "end: true の手順に next は書かない")
                if not s.get("end") and not nxt:
                    self.err(label, sid, "next がない（最終手順なら end: true を書く）")
                targets = []
                for n in as_list(nxt):
                    if isinstance(n, dict):
                        if not n.get("when") or not n.get("to"):
                            self.err(label, sid, "分岐は {when, to} で書く")
                        targets.append(n.get("to"))
                    else:
                        targets.append(n)
                if s.get("type") == "decision":
                    if len(targets) < 2 or not all(isinstance(n, dict) for n in as_list(nxt)):
                        self.err(label, sid, "decision には {when, to} の分岐が2つ以上必要")
                for t in targets:
                    if t not in steps:
                        self.err(label, sid, f"next「{t}」がこのフローの手順にない")
                    else:
                        edges[sid].append(t)
            for r in as_list(fl.get("removed_steps")):
                if isinstance(r, dict):
                    self.refs(label, iid, "removed_steps.as_is_refs", r.get("as_is_refs"), {"EV"})
                    self.as_is_tense(label, iid, r.get("as_is_refs"), "removed_steps.as_is_refs")
                    self.refs(label, iid, "removed_steps.refs", r.get("refs"), {"EV"})
            if fl.get("start") in steps:
                seen = self.reach([fl["start"]], edges)
                for sid in steps:
                    if sid not in seen:
                        self.err(label, sid, "start から到達できない")
                # every step must lead to an end; a send-back loop is fine as long as some branch leaves it
                ends = [sid for sid, s in steps.items() if s.get("end")]
                if not ends:
                    self.err(label, iid, "end: true の手順（終了）がない")
                else:
                    back = defaultdict(list)
                    for a, bs in edges.items():
                        for b in bs:
                            back[b].append(a)
                    done = self.reach(ends, back)
                    for sid in steps:
                        if sid in seen and sid not in done:
                            self.err(label, sid, "どの終了手順（end: true）にもたどり着けない（差戻しのループなら、抜ける分岐を書く）")

    @staticmethod
    def reach(starts, edges):
        seen, todo = set(), list(starts)
        while todo:
            cur = todo.pop()
            if cur in seen:
                continue
            seen.add(cur)
            todo.extend(edges.get(cur, []))
        return seen

    @staticmethod
    def branch_state(n):
        """(entity, [states]) of a branch taken in a known state ({when, to, state: {entity, in}}), else None."""
        st = n.get("state") if isinstance(n, dict) else None
        if not isinstance(st, dict) or not isinstance(st.get("entity"), str) or not st["entity"]:
            return None
        ins = st.get("in")
        ins = [ins] if isinstance(ins, str) else ins
        if not isinstance(ins, list) or not ins or not all(isinstance(x, str) and x for x in ins):
            return None
        return st["entity"], ins

    def check_step_states(self, label, sid, s, ents):
        """A step's transition and its branches' state and rule: what the path check follows."""
        tr = s.get("transition")
        if tr is not None:
            eid, to = tr.get("entity"), tr.get("to")
            if not eid or not to:
                self.err(label, sid, "transition は {entity: E-xxx, to: 状態} で書く")
            elif self.ref(label, sid, "transition.entity", eid, {"E"}) and eid in ents:
                if to not in ents[eid][0]:
                    self.err(label, sid, f"transition.to「{to}」が {eid} の states にない")
                if eid not in as_list(s.get("writes")):
                    self.err(label, sid, f"transition の {eid} が writes にない（状態を変える手順はそのエンティティを書く）")
        unread = []
        for n in as_list(s.get("next")):
            if not isinstance(n, dict):
                continue
            when = n.get("when")
            if "rule" in n:
                if isinstance(n["rule"], str) and n["rule"].strip():
                    self.ref(label, sid, "next.rule", n["rule"], {"BR"})
                else:
                    self.err(label, sid, f"分岐「{when}」の rule は BR-xxx の ID で書く")
            if "state" not in n:
                continue
            st = self.branch_state(n)
            if st is None:
                self.err(label, sid, f"分岐「{when}」の state は {{entity: E-xxx, in: [状態, ...]}} で書く")
                continue
            eid, ins = st
            if self.ref(label, sid, "next.state.entity", eid, {"E"}) and eid in ents:
                bad = [x for x in ins if x not in ents[eid][0]]
                if bad:
                    self.err(label, sid, f"分岐「{when}」の state.in「{'、'.join(bad)}」が {eid} の states にない")
                if eid not in as_list(s.get("reads")) and eid not in unread:
                    unread.append(eid)
        for eid in unread:
            self.warn(label, sid, f"分岐が {eid} の状態で分かれるのに、この手順の reads に {eid} がない")

    def state_changes(self, start, eid, steps):
        """The first steps on the paths from start that move eid to another state: [(step id, state)].
        A path also stops at a step whose own branches test eid's state again."""
        found, seen, todo = [], set(), [start]
        while todo:
            cur = todo.pop()
            if cur in seen or cur not in steps:
                continue
            seen.add(cur)
            s = steps[cur]
            tr = s.get("transition")
            if isinstance(tr, dict) and tr.get("entity") == eid and tr.get("to"):
                found.append((cur, tr["to"]))
                continue
            if any((self.branch_state(n) or ("",))[0] == eid for n in as_list(s.get("next"))):
                continue
            todo.extend(n.get("to") if isinstance(n, dict) else n for n in as_list(s.get("next")))
        return sorted(found)

    def check_rule_paths(self):
        """Follow each branch taken in a known state to the steps that change that state. A change that a rule
        forbids, or that the entity's transitions do not have, is an error naming the rule and the steps."""
        label = "model/flows.yaml"
        ents = self.entity_states()
        forbidden = defaultdict(list)   # (entity, from, to) -> [rule]
        d = self.data.get("domain.yaml")
        for r in as_list(d.get("rules") if isinstance(d, dict) else []):
            if r.get("status") == "retired":
                continue
            for fb in as_list(r.get("forbids")):
                for f in as_list(fb.get("from")):
                    forbidden[(r.get("entity"), f, fb.get("to"))].append(r)
        for fl in as_list(self.data.get("flows.yaml")):
            steps = {s.get("id"): s for s in as_list(fl.get("steps")) if s.get("id")}
            for sid, s in steps.items():
                for n in as_list(s.get("next")):
                    st = self.branch_state(n)
                    if not st or st[0] not in ents:
                        continue
                    eid, ins = st
                    states, trs = ents[eid]
                    ins = [x for x in ins if x in states]   # other states are reported by check_step_states
                    for tid, to in self.state_changes(n.get("to"), eid, steps):
                        if to not in states:
                            continue
                        by_rule, missing = defaultdict(list), []
                        for x in ins:
                            if x == to:
                                continue
                            for r in forbidden.get((eid, x, to), []):
                                by_rule[r.get("id")].append(x)
                            # without transitions the state model is not drawn yet (a warning of its own): nothing to miss
                            if not forbidden.get((eid, x, to)) and trs and (x, to) not in trs:
                                missing.append(x)
                        head, tail = f"分岐「{n.get('when')}」（{eid} が ", f"）から {tid} で {to} に遷移する"
                        for rid, xs in by_rule.items():
                            stmt = ((self.items.get(rid) or {}).get("item") or {}).get("statement")
                            self.err(label, sid, head + "・".join(xs) + tail + f"。{rid}（{stmt}）に反する")
                        if missing:
                            self.err(label, sid, head + "・".join(missing) + tail + f"が、{eid} の transitions に "
                                     + "、".join(f"{x}→{to}" for x in missing) + " がない")

    def as_is_tense(self, label, owner, ids, field="as_is_refs"):
        """as_is_refs are the current way of working, so they must not cite to-be evidence."""
        for e in as_list(ids):
            tense = (self.evidence.get(e) or {}).get("tense")
            if tense == "to-be":
                self.err(label, owner, f"{field}: {e} は将来（to-be）の根拠。現行の根拠（as-is か mixed）を指す")
            elif tense == "unknown":
                self.warn(label, owner, f"{field}: {e} は時制が不明（unknown）の根拠。現行のことか確かめる")

    # ---------- stage 6 ----------
    def check_functions(self):
        d = self.data.get("functions.yaml")
        if d is None:
            return
        label = "model/functions.yaml"
        for f in as_list(d):
            iid = self.common(label, f, "function")
            self.require(label, iid, f, ["name", "category", "context", "summary"])
            self.enum(label, iid, f, "type", {"screen", "batch", "report", "interface", "api", "other"})
            self.enum(label, iid, f, "priority", {"must", "should", "could"})
            self.enum(label, iid, f, "change", {"new", "changed", "kept"})
            self.text(label, iid, "name", f.get("name"))
            self.text(label, iid, "summary", f.get("summary"))
            for k in ("inputs", "outputs", "rules"):
                if f.get(k) is not None and not isinstance(f.get(k), list):
                    self.err(label, iid, f"{k} はリストで書く")
                for v in as_list(f.get(k)):
                    if not (k == "rules" and self.is_rule_ref(v)):   # a BR ID: its statement is checked in domain.yaml
                        self.text(label, iid, k, v)
            if f.get("summary") and not str(f["summary"]).rstrip().endswith("。"):
                self.err(label, iid, "summary は「。」で終わる文にする")
            if not f.get("steps") and not f.get("supporting"):
                self.err(label, iid, "どの手順からも使われていない（補助機能なら supporting: true と理由）")
            if f.get("supporting") and not f.get("supporting_reason"):
                self.err(label, iid, "supporting: true には supporting_reason が必要")
            if f.get("basis") == "proposed" and not f.get("goals"):
                self.err(label, iid, "proposed の機能には goals（どの目標のためか）が必要")
            ents = f.get("entities") or {}
            if not isinstance(ents, dict):
                self.err(label, iid, "entities は {E-xxx: CRUD} のマッピングで書く")
            else:
                for k, v in ents.items():
                    if not re.fullmatch(r"[CRUD]+", str(v)):
                        self.err(label, iid, f"entities.{k}: 「{v}」は C/R/U/D の組み合わせで書く")

    def check_functions_refs(self):
        label = "model/functions.yaml"
        step_fn = {}
        step_obj = {}
        for fl in as_list(self.data.get("flows.yaml")):
            for s in as_list(fl.get("steps")):
                step_obj[s.get("id")] = s
                if s.get("function"):
                    step_fn[s["id"]] = s["function"]
        fns = as_list(self.data.get("functions.yaml"))
        for f in fns:
            iid = f.get("id")
            self.ref(label, iid, "context", f.get("context"), {"BC"})
            self.refs(label, iid, "actors", f.get("actors"), {"AC"})
            self.refs(label, iid, "steps", f.get("steps"), {"STEP"})
            self.refs(label, iid, "external_systems", f.get("external_systems"), {"XS"})
            self.refs(label, iid, "goals", f.get("goals"), {"G"})
            ents = f.get("entities") if isinstance(f.get("entities"), dict) else {}
            for e in ents:
                self.ref(label, iid, "entities", e, {"E"})
            for r in as_list(f.get("rules")):
                if self.is_rule_ref(r):
                    self.ref(label, iid, "rules", r.strip(), {"BR"})
            for sid in as_list(f.get("steps")):
                if sid in step_obj and step_fn.get(sid) != iid:
                    self.err(label, iid, f"steps に {sid} があるが、その手順の function は {step_fn.get(sid)}")
                s = step_obj.get(sid) or {}
                for e in as_list(s.get("reads")):
                    if "R" not in str(ents.get(e, "")):
                        self.err(label, iid, f"手順 {sid} が {e} を読むのに entities に R がない")
                for e in as_list(s.get("writes")):
                    if not re.search(r"[CU]", str(ents.get(e, ""))):
                        self.err(label, iid, f"手順 {sid} が {e} を書くのに entities に C/U がない")
        fn_steps = {f.get("id"): set(as_list(f.get("steps"))) for f in fns}
        for sid, fid in step_fn.items():
            if fid in fn_steps and sid not in fn_steps[fid]:
                self.err("model/flows.yaml", sid, f"function {fid} の steps にこの手順がない")
        # every entity is created by some function, unless it comes from outside the system
        created = {e for f in fns if isinstance(f.get("entities"), dict) for e, v in f["entities"].items() if "C" in str(v)}
        concepts = self.data.get("concepts.yaml") or {}
        ents = [e for e in as_list(concepts.get("entities") if isinstance(concepts, dict) else []) if e.get("status") != "retired"]
        missing = [f'{e.get("id")} {e.get("name")}' for e in ents if e.get("id") not in created]
        if missing:
            self.warn(label, None, f"どの機能も作成（C）しないエンティティ {len(missing)} 件: {'、'.join(missing)}"
                                   "（作る機能が抜けていないか確かめる。初期データや他システムから入るなら、その旨を questions.yaml か overview の constraints に書く）")

    # ---------- stage 7 ----------
    def check_ontology(self):
        d = self.data.get("ontology.yaml")
        if d is None:
            return
        label = "model/ontology.yaml"
        if not isinstance(d, dict):
            self.err(label, None, "object_types / link_types / action_types のマッピングで書く")
            return
        ot_api, at_api = Counter(), Counter()
        for o in as_list(d.get("object_types")):
            iid = self.common(label, o, "object-type")
            self.require(label, iid, o, ["name", "api_name", "entity", "title_property", "properties"])
            if o.get("api_name"):
                ot_api[o["api_name"]] += 1
                if not PASCAL.match(o["api_name"]):
                    self.err(label, iid, f"api_name「{o['api_name']}」は PascalCase にする")
            pnames, papi = set(), Counter()
            for p in as_list(o.get("properties")):
                if not isinstance(p, dict):
                    self.err(label, iid, "properties の各要素はマッピングで書く")
                    continue
                pnames.add(p.get("name"))
                self.require(label, iid, p, ["name", "api_name"])
                self.enum(label, iid, p, "type", {"string", "number", "date", "datetime", "boolean", "enum", "reference"})
                if p.get("api_name"):
                    papi[p["api_name"]] += 1
                    if not CAMEL.match(p["api_name"]):
                        self.err(label, iid, f"プロパティ api_name「{p['api_name']}」は camelCase にする")
                if p.get("type") == "enum" and not p.get("values"):
                    self.err(label, iid, f"enum プロパティ「{p.get('name')}」に values がない")
                if p.get("type") == "reference" and not p.get("target"):
                    self.err(label, iid, f"reference プロパティ「{p.get('name')}」に target がない")
            for k, n in papi.items():
                if n > 1:
                    self.err(label, iid, f"プロパティ api_name「{k}」が重複している")
            if o.get("title_property") and o["title_property"] not in pnames:
                self.err(label, iid, f"title_property「{o['title_property']}」が properties にない")
        for k, n in ot_api.items():
            if n > 1:
                self.err(label, None, f"オブジェクト型の api_name「{k}」が重複している")
        for lt in as_list(d.get("link_types")):
            iid = self.common(label, lt, "link-type")
            self.require(label, iid, lt, ["name", "from", "to", "relationship"])
            self.enum(label, iid, lt, "cardinality", {"1:1", "1:N", "N:1", "N:M"})
        for a in as_list(d.get("action_types")):
            iid = self.common(label, a, "action-type")
            self.require(label, iid, a, ["name", "api_name", "function", "effects"])
            if a.get("api_name"):
                at_api[a["api_name"]] += 1
                if not CAMEL.match(a["api_name"]):
                    self.err(label, iid, f"api_name「{a['api_name']}」は camelCase にする")
            self.text(label, iid, "name", a.get("name"))
        for k, n in at_api.items():
            if n > 1:
                self.err(label, None, f"アクション型の api_name「{k}」が重複している")

    def check_ontology_refs(self):
        d = self.data.get("ontology.yaml")
        if not isinstance(d, dict):
            return
        label = "model/ontology.yaml"
        concepts = self.data.get("concepts.yaml") or {}
        ents = {e.get("id"): e for e in as_list(concepts.get("entities") if isinstance(concepts, dict) else [])}
        rels = {r.get("id"): r for r in as_list(concepts.get("relationships") if isinstance(concepts, dict) else [])}
        ent_ot = {}
        for o in as_list(d.get("object_types")):
            iid = o.get("id")
            if self.ref(label, iid, "entity", o.get("entity"), {"E"}):
                ent_ot.setdefault(o["entity"], iid)
            if o.get("is_a"):
                self.ref(label, iid, "is_a", o["is_a"], {"OT"})
            ent = ents.get(o.get("entity")) or {}
            attrs = {a.get("name") for a in as_list(ent.get("attributes")) if isinstance(a, dict)}
            for p in as_list(o.get("properties")):
                if not isinstance(p, dict):
                    continue
                if p.get("type") == "reference" and p.get("target"):
                    self.ref(label, iid, "properties.target", p["target"], {"OT"})
                if p.get("attribute"):
                    if ent and p["attribute"] not in attrs:
                        self.err(label, iid, f"プロパティ「{p.get('name')}」の attribute「{p['attribute']}」がエンティティにない")
                elif p.get("type") != "reference" and not p.get("from_states"):
                    self.warn(label, iid, f"プロパティ「{p.get('name')}」に attribute がない（属性は concepts.yaml に書く）")
                if p.get("from_states") and ent:
                    if list(as_list(p.get("values"))) != list(as_list(ent.get("states"))):
                        self.err(label, iid, f"プロパティ「{p.get('name')}」の values がエンティティの states と一致しない")
        for e in ents:
            if e not in ent_ot and ents[e].get("status") != "retired":
                self.warn(label, e, "対応するオブジェクト型がない")
        for lt in as_list(d.get("link_types")):
            iid = lt.get("id")
            ok_f = self.ref(label, iid, "from", lt.get("from"), {"OT"})
            ok_t = self.ref(label, iid, "to", lt.get("to"), {"OT"})
            if self.ref(label, iid, "relationship", lt.get("relationship"), {"R"}) and ok_f and ok_t:
                r = rels.get(lt["relationship"]) or {}
                if ent_ot.get(r.get("from")) != lt.get("from") or ent_ot.get(r.get("to")) != lt.get("to"):
                    self.err(label, iid, f"from/to が関連 {lt['relationship']} の from/to エンティティと一致しない")
                elif lt.get("cardinality") and r.get("cardinality") and lt["cardinality"] != r["cardinality"]:
                    self.err(label, iid, f"多重度 {lt['cardinality']} が関連 {lt['relationship']} の多重度 {r['cardinality']} と一致しない")
        for a in as_list(d.get("action_types")):
            iid = a.get("id")
            self.ref(label, iid, "function", a.get("function"), {"F"})
            self.refs(label, iid, "actors", a.get("actors"), {"AC"})
            for pre in as_list(a.get("preconditions")):
                if self.is_rule_ref(pre):
                    self.ref(label, iid, "preconditions", pre.strip(), {"BR"})
            for eff in as_list(a.get("effects")):
                if not isinstance(eff, dict) or len(eff) != 1:
                    self.err(label, iid, "effects の各要素は {create|modify|delete|raise: ID} で書く")
                    continue
                (k, v), = eff.items()
                if k in ("create", "modify", "delete"):
                    self.ref(label, iid, f"effects.{k}", v, {"OT"})
                elif k == "raise":
                    self.ref(label, iid, "effects.raise", v, {"DE"})
                else:
                    self.err(label, iid, f"effects のキー「{k}」は create/modify/delete/raise のいずれか")
        # action types are derived from the functions' CRUD: every C/U/D shows up in the effects, and nothing more
        kind = {"C": "create", "U": "modify", "D": "delete"}
        jp = {"create": "作成", "modify": "変更", "delete": "削除"}
        fns = {f.get("id"): f for f in as_list(self.data.get("functions.yaml")) if isinstance(f, dict)}

        def writes(f):
            ents_f = f.get("entities") if isinstance(f.get("entities"), dict) else {}
            return {(kind[c], ent_ot[e]) for e, v in ents_f.items() for c in str(v) if c in kind and e in ent_ot}
        by_fn = defaultdict(list)
        for a in as_list(d.get("action_types")):
            by_fn[a.get("function")].append(a)
        no_action = []
        for fid, f in fns.items():
            need = writes(f)
            if not need or f.get("status") == "retired":
                continue
            if not by_fn.get(fid):
                no_action.append(fid)
                continue
            have = {(k, v) for a in by_fn[fid] for eff in as_list(a.get("effects")) if isinstance(eff, dict) for k, v in eff.items()}
            lack = sorted(need - have, key=lambda kv: (kv[1], kv[0]))
            if lack:
                self.warn(label, fid, "機能の CRUD にある書き込みが、アクション型の effects にない: " + "、".join(f"{jp[k]} {v}" for k, v in lack))
        if no_action:
            self.warn(label, None, f"データを書き込む機能にアクション型がない {len(no_action)} 件: {', '.join(map(str, no_action))}"
                                   "（システムが自動で行う処理なら actors を空にして作る）")
        for a in as_list(d.get("action_types")):
            f = fns.get(a.get("function"))
            if not f:
                continue
            allowed = writes(f)
            for eff in as_list(a.get("effects")):
                if isinstance(eff, dict) and len(eff) == 1:
                    (k, v), = eff.items()
                    if k in jp and (k, v) not in allowed:
                        self.warn(label, a.get("id"), f"effects の{jp[k]} {v} が機能 {a.get('function')} の CRUD にない")

    # answer.aggregate: how the answer properties are combined; the last four need one number property
    CQ_AGG = ("list", "count", "sum", "min", "max", "avg")
    CQ_NUMERIC = ("sum", "min", "max", "avg")
    CQ_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    CQ_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?$")

    def check_cq(self):
        self.cq_cases = {}   # CQ id -> the result of each of its cases, for _report.yaml
        d = self.data.get("cq.yaml")
        if d is None:
            return
        label = "model/cq.yaml"
        onto = self.data.get("ontology.yaml") or {}
        lts = {lt.get("id"): lt for lt in as_list(onto.get("link_types") if isinstance(onto, dict) else [])}
        ots = {o.get("id"): o for o in as_list(onto.get("object_types") if isinstance(onto, dict) else []) if isinstance(o, dict)}
        items = as_list(d)
        if not 10 <= len(items) <= 30:
            self.warn(label, None, f"コンピテンシー質問が {len(items)} 件（目安は 10〜30 件）")
        no_answer = []
        for q in items:
            iid = self.common(label, q, "competency-question")
            self.require(label, iid, q, ["question"])
            if not isinstance(q.get("answerable"), bool):
                self.err(label, iid, "answerable は true / false で書く")
            self.refs(label, iid, "goals", q.get("goals"), {"G"})
            path = as_list(q.get("path"))
            if q.get("answerable") is False:
                self.require(label, iid, q, ["reason", "question_ref"])
                if q.get("question_ref"):
                    self.ref(label, iid, "question_ref", q["question_ref"], {"Q", "A", "C"})
                continue
            if not path or len(path) % 2 == 0:
                self.err(label, iid, "path は OT, LT, OT, ... の奇数個で書く")
                continue
            ok = True
            for i, v in enumerate(path):
                ok &= self.ref(label, iid, "path", v, {"OT"} if i % 2 == 0 else {"LT"})
            if not ok:
                continue
            for i in range(1, len(path), 2):
                lt = lts.get(path[i]) or {}
                ends = {lt.get("from"), lt.get("to")}
                if {path[i - 1], path[i + 1]} != ends and not (path[i - 1] == path[i + 1] and ends == {path[i - 1]}):
                    self.err(label, iid, f"path がつながっていない: {path[i-1]} - {path[i]} - {path[i+1]}")
            if q.get("answer") is None:
                no_answer.append(iid)
                if q.get("cases"):
                    self.err(label, iid, "cases は answer と一緒に書く（例の答えは answer の求め方で出す）")
            else:
                self.check_cq_answer(label, iid, q, set(path[0::2]), ots)
        if no_answer:
            self.warn(label, None, f"答えに使うプロパティ（answer.properties）がない質問 {len(no_answer)} 件: {', '.join(map(str, no_answer))}"
                                   "（経路がつながるだけでなく、答えの値をモデルから取れるかを確かめるために書く）")
        used = {v for q in items if q.get("answerable") for i, v in enumerate(as_list(q.get("path"))) if i % 2 == 0}
        live = [o for o in ots.values() if o.get("status") != "retired"]
        unseen = [f'{o.get("id")} {o.get("name")}' for o in live if o.get("id") not in used]
        if live and unseen:
            self.warn(label, None, f"どの質問の経路にも出てこないオブジェクト型 {len(unseen)} 件: {'、'.join(unseen)}"
                                   "（問うべき質問が抜けていないか、要らない型でないかを確かめる）")

    def check_cq_answer(self, label, iid, q, on_path, ots):
        """answer: the properties that hold the answer, how they are combined (aggregate), as of when (at), per what
        (group_by) and narrowed how (filters); cases: examples of objects and the answer expected from them. Every
        property the question uses must be in the model, so a missing one makes the question unanswerable."""
        ans = q["answer"]
        missing = {}   # object type -> names the question uses that the type does not have
        cases = [c for c in as_list(q.get("cases")) if isinstance(c, dict)]
        # An unquoted 2026-04-01 is a date object to YAML: keep the ISO text instead, so that everything after the
        # validator (the baseline, build.py, which turns items into JSON) sees text as it was written.
        for f in as_list(ans.get("filters")):
            if isinstance(f.get("values"), list):
                f["values"] = [self.cq_plain(v) for v in f["values"]]
        for c in cases:
            for k in ("at", "expected"):
                if k in c:
                    c[k] = self.cq_plain(c[k])
            for g in as_list(c.get("given")):
                if isinstance(g.get("values"), dict):
                    g["values"] = {k: self.cq_plain(v) for k, v in g["values"].items()}

        def prop(where, ref):
            """The property an OT-xxx.<name or api_name> reference names, or None (reported)."""
            m = re.match(r"^(OT-\d{3,})\.(.+)$", ref) if isinstance(ref, str) else None
            if not m:
                self.err(label, iid, f"{where}: 「{ref}」は OT-xxx.プロパティ名 の形で書く")
            elif m.group(1) not in on_path:
                self.err(label, iid, f"{where}: {m.group(1)} が path にない（答えは経路上のオブジェクト型から取る）")
            else:
                p = self.cq_property(ots.get(m.group(1)), m.group(2))
                if p is None and m.group(2) not in missing.setdefault(m.group(1), []):
                    missing[m.group(1)].append(m.group(2))
                return p
            return None

        if not ans.get("properties"):
            self.err(label, iid, "answer.properties がない（答えになるプロパティを OT-xxx.プロパティ名 で書く）")
        self.refs_list(label, iid, "answer.properties", ans.get("properties"))
        answer = [(r, prop("answer.properties", r)) for r in as_list(ans.get("properties"))]
        agg = ans.get("aggregate") or "list"
        if agg not in self.CQ_AGG:
            self.err(label, iid, f"answer.aggregate: 「{agg}」は {' | '.join(self.CQ_AGG)} のいずれでもない")
        elif agg in self.CQ_NUMERIC:
            bad = [f"「{r}」は {p.get('type')}" for r, p in answer if p is not None and p.get("type") != "number"]
            if len(answer) != 1 or bad:
                self.err(label, iid, f"answer.aggregate が {agg} のときは answer.properties に number のプロパティを1つだけ書く"
                                     + (f"（{'、'.join(bad)}）" if bad else ""))
        if ans.get("at") is not None:
            p = prop("answer.at", ans["at"])
            if p is not None and p.get("type") not in ("date", "datetime"):
                self.err(label, iid, f"answer.at: 「{ans['at']}」は date か datetime のプロパティにする（いまは {p.get('type')}）")
        self.refs_list(label, iid, "answer.group_by", ans.get("group_by"))
        for g in as_list(ans.get("group_by")):
            prop("answer.group_by", g)
        for f in as_list(ans.get("filters")):
            if not f.get("property") or not f.get("condition"):
                self.err(label, iid, "answer.filters の各要素は {property, condition} で書く")
            p = prop("answer.filters", f["property"]) if f.get("property") else None
            if "values" in f:
                where = f"answer.filters「{f.get('property')}」.values"
                if not isinstance(f["values"], list) or not f["values"]:
                    self.err(label, iid, f"{where}: プロパティがとる値をリストで書く")
                elif p is not None:
                    for v in f["values"]:
                        problem = self.cq_value_problem(p, v)
                        if problem:
                            self.err(label, iid, f"{where}: {problem}")
            self.text(label, iid, "answer.filters.condition", f.get("condition"))
        self.text(label, iid, "answer.expected", ans.get("expected"))

        for n, c in enumerate(cases, 1):
            tag = f"ケース「{short(c['name'])}」" if c.get("name") else f"ケース {n}"
            if not c.get("name"):
                self.err(label, iid, f"{tag}: 必須項目 name がない")
            self.text(label, iid, "cases.name", c.get("name"))
            if ans.get("at") is not None:
                if c.get("at") is None:
                    self.err(label, iid, f"{tag}: answer.at があるので at（どの時点で問うか）を書く")
                elif self.cq_when(c["at"], "any") is None:
                    self.err(label, iid, f"{tag}: at「{c['at']}」は日付（YYYY-MM-DD）か日時（YYYY-MM-DDTHH:MM）で書く")
            elif c.get("at") is not None:
                self.warn(label, iid, f"{tag}: answer.at がないので at は使われない")
            for k, g in enumerate(as_list(c.get("given")), 1):
                gt = g.get("type")
                if not gt:
                    self.err(label, iid, f"{tag}: given の {k} 件目に type がない")
                    continue
                if gt not in on_path:
                    self.err(label, iid, f"{tag}: given の {k} 件目の {gt} が path にない")
                    continue
                for key, v in (g.get("values") or {}).items():
                    p = self.cq_property(ots.get(gt), key)
                    if p is None:
                        if key not in missing.setdefault(gt, []):
                            missing[gt].append(key)
                        continue
                    problem = self.cq_value_problem(p, v)
                    if problem:
                        self.err(label, iid, f"{tag}: given の {k} 件目（{gt}）の「{key}」: {problem}")
            exp = c.get("expected")
            if exp is None:
                self.err(label, iid, f"{tag}: 必須項目 expected がない")
            elif agg in self.CQ_NUMERIC + ("count",) and (not isinstance(exp, (int, float)) or isinstance(exp, bool)):
                self.err(label, iid, f"{tag}: expected「{short(exp)}」は数値で書く（aggregate が {agg}）")
            elif agg == "list" and any(isinstance(x, (list, dict)) or x is None for x in as_list(exp)):
                self.err(label, iid, f"{tag}: expected は答えの見出し（title_property）の値か、そのリストで書く")
            self.cq_case_coverage(label, iid, tag, ans, c, ots)
        if missing:
            self.err(label, iid, f"{iid} に答えられない: " + "、".join(f"{ot} にプロパティ" + "".join(f"「{x}」" for x in names) + "がない"
                                                                for ot, names in missing.items()))
        if not cases:
            return
        results = []
        broken = any(e.startswith(f"ERROR {label}: {iid}: ") for e in self.errors)   # its shape errors included
        for n, c in enumerate(cases, 1):
            computed, reason = (None, "質問か例にエラーがある") if broken else self.cq_evaluate(ans, c, ots)
            r = {"name": c.get("name") or f"ケース {n}"}
            if reason:
                r.update(result="not_evaluated", reason=reason)
            else:
                r.update(result="pass" if self.cq_same(agg, c.get("expected"), computed) else "fail", computed=self.cq_plain(computed))
            r["expected"] = self.cq_plain(c.get("expected"))
            results.append(r)
        for r in results:
            if r["result"] == "fail":
                got = r["computed"]
                self.err(label, iid, f"ケース「{short(r['name'])}」: 期待値 {self.cq_show(r['expected'])}、"
                                     f"与えたデータからは {self.cq_show(got) if got not in (None, []) else '該当なし'}")
        self.cq_cases[iid] = results

    def cq_case_coverage(self, label, iid, tag, ans, c, ots):
        """Warn when a given object leaves out a property a condition uses: the case then does not test that condition."""
        conds = [ans.get("at")] + as_list(ans.get("group_by")) + [f.get("property") for f in as_list(ans.get("filters"))]
        lacking = []
        for k, g in enumerate(as_list(c.get("given")), 1):
            vals = g.get("values") or {}
            names = []
            for ref in conds:
                m = re.match(r"^(OT-\d{3,})\.(.+)$", ref) if isinstance(ref, str) else None
                p = self.cq_property(ots.get(m.group(1)), m.group(2)) if m and m.group(1) == g.get("type") else None
                if p is not None and p.get("name") not in vals and p.get("api_name") not in vals and p.get("name") not in names:
                    names.append(p.get("name"))
            if names:
                lacking.append(f"{k} 件目に" + "".join(f"「{x}」" for x in names))
        if lacking:
            self.warn(label, iid, f"{tag}: 条件に使うプロパティを書いていないオブジェクトがある（その条件を確かめられない）: {'、'.join(lacking)}")

    @staticmethod
    def cq_property(o, name):
        """The property of object type o whose name or api_name is name."""
        for p in as_list((o or {}).get("properties")):
            if isinstance(p, dict) and name in (p.get("name"), p.get("api_name")):
                return p
        return None

    @classmethod
    def cq_when(cls, v, kind):
        """v as a naive datetime when it is a date ("date"), a date and time ("datetime") or either ("any"); else None.
        A date alone is its 0:00, and a time with an offset is converted to UTC. YAML reads an unquoted 2026-04-01 as a
        date and 2026-04-01 09:00:00 as a datetime, but leaves 2026-04-01T09:00 as text. The text is matched first:
        fromisoformat reads more forms in later Pythons, and in 3.9 not a trailing Z."""
        import datetime as dt
        out = None
        if isinstance(v, dt.datetime):
            out = v if kind != "date" else None
        elif isinstance(v, dt.date):
            out = dt.datetime(v.year, v.month, v.day) if kind != "datetime" else None
        elif isinstance(v, str):
            s = v.strip()
            try:
                if kind != "datetime" and cls.CQ_DATE.match(s):
                    d = dt.date.fromisoformat(s)
                    out = dt.datetime(d.year, d.month, d.day)
                elif kind != "date" and cls.CQ_DATETIME.match(s):
                    out = dt.datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
            except ValueError:
                out = None
        if out is not None and out.tzinfo is not None:
            out = out.astimezone(dt.timezone.utc).replace(tzinfo=None)
        return out

    def cq_value_problem(self, p, v):
        """Why v cannot be a value of property p (a filter value or a value in a case), or None."""
        t = p.get("type")
        if v is None:
            return "値が空"
        if isinstance(v, (list, dict)):
            return f"「{short(v)}」は値を1つずつ書く"
        if t == "number":
            return None if isinstance(v, (int, float)) and not isinstance(v, bool) else f"「{short(v)}」は数値で書く"
        if t == "boolean":
            return None if isinstance(v, bool) else f"「{short(v)}」は true か false で書く"
        if t == "date":
            return None if self.cq_when(v, "date") else f"「{short(v)}」は日付（YYYY-MM-DD）で書く"
        if t == "datetime":
            return None if self.cq_when(v, "datetime") else f"「{short(v)}」は日時（YYYY-MM-DDTHH:MM）で書く"
        if t == "enum":
            vals = [str(x) for x in as_list(p.get("values"))]
            return None if str(v) in vals else f"「{short(v)}」は「{p.get('name')}」の values（{' | '.join(vals)}）にない"
        if isinstance(v, bool):   # yes/no/on/off unquoted are read as true/false
            return f"「{v}」は文字列で書く（引用符で囲む）"
        return None

    def cq_norm(self, p, v):
        """v in the form values of property p are compared in: datetime, number, bool or text; None when it has none."""
        t = p.get("type")
        if t in ("date", "datetime"):
            return self.cq_when(v, t)
        if t == "number":
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        if t == "boolean":
            return v if isinstance(v, bool) else None
        return None if v is None or isinstance(v, (list, dict)) else str(v)

    def cq_evaluate(self, ans, case, ots):
        """The answer a case's given objects produce: (value, None), or (None, why it is not computed). Kept small on
        purpose: one object type, filters that list their values, and no walking of links."""
        agg = ans.get("aggregate") or "list"
        refs = as_list(ans.get("properties"))
        types = sorted({r.split(".", 1)[0] for r in refs})
        if len(types) != 1:
            return None, "答えのプロパティが複数のオブジェクト型にまたがる"
        ot = types[0]
        o = ots.get(ot) or {}
        parts = [("絞り込み", f.get("property")) for f in as_list(ans.get("filters"))]
        parts += [("時点", ans.get("at"))] if ans.get("at") else []
        parts += [("単位", g) for g in as_list(ans.get("group_by"))]
        for kind, ref in parts:
            if not str(ref).startswith(ot + "."):
                return None, f"{kind}「{ref}」が {ot} のプロパティでない（リンクをたどる計算はしない）"
        for f in as_list(ans.get("filters")):
            if not f.get("values"):
                return None, f"絞り込み「{f.get('property')}」に values がない（条件が文章だけ）"
        for g in as_list(case.get("given")):
            if g.get("type") != ot:
                return None, f"{ot} 以外のオブジェクト（{g.get('type')}）がある（リンクをたどる計算はしない）"

        def p_of(ref):
            return self.cq_property(o, ref.split(".", 1)[1])

        def val(g, p):
            vals = g.get("values") or {}
            key = p.get("name") if p.get("name") in vals else p.get("api_name")
            return self.cq_norm(p, vals.get(key))

        target = p_of(refs[0])
        if agg == "list":
            target = self.cq_property(o, o.get("title_property"))
            if target is None or not any(p_of(r) is target for r in refs):
                return None, f"一覧の答えに {ot} の見出し「{o.get('title_property')}」がない"
        objs = list(as_list(case.get("given")))
        if ans.get("at"):
            when, at_p = self.cq_when(case.get("at"), "any"), p_of(ans["at"])
            objs = [g for g in objs if val(g, at_p) is not None and val(g, at_p) <= when]
        for f in as_list(ans.get("filters")):
            fp = p_of(f["property"])
            allowed = [self.cq_norm(fp, v) for v in f["values"]]
            objs = [g for g in objs if val(g, fp) is not None and val(g, fp) in allowed]
        keys = [p_of(r) for r in as_list(ans.get("group_by"))]
        groups = []
        for g in objs:
            k = [val(g, p) for p in keys]
            if k not in groups:
                groups.append(k)
        if len(groups) > 1:
            return None, f"与えたデータが group_by で {len(groups)} 組に分かれる（1 組なら比べられる）"
        if agg == "count":
            return len(objs), None
        got = [val(g, target) for g in objs]
        if any(x is None for x in got):
            return None, f"「{target.get('name')}」の値がないオブジェクトがある"
        if agg == "list":
            return got, None
        if not got:
            return (0, None) if agg == "sum" else (None, None)
        return {"sum": sum(got), "min": min(got), "max": max(got), "avg": sum(got) / len(got)}[agg], None

    def cq_same(self, agg, expected, computed):
        """Whether a case's expected answer equals the computed one: numbers numerically, lists as sets of text."""
        if agg == "list":
            return sorted(str(self.cq_plain(x)) for x in as_list(expected)) == sorted(str(self.cq_plain(x)) for x in as_list(computed))
        if computed is None or not isinstance(expected, (int, float)) or isinstance(expected, bool):
            return False
        return abs(expected - computed) <= 1e-9 * max(1.0, abs(expected), abs(computed))

    @staticmethod
    def cq_plain(v):
        """A value as _report.yaml and the messages show it: whole numbers without .0, dates and times in ISO form."""
        if isinstance(v, list):
            return [Validator.cq_plain(x) for x in v]
        if isinstance(v, float):
            return int(v) if v.is_integer() else round(v, 10)
        if hasattr(v, "hour"):
            return v.isoformat(timespec="seconds" if v.second else "minutes")
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return v

    @staticmethod
    def cq_show(v):
        return "、".join(str(x) for x in v) if isinstance(v, list) else str(v)

    def refs_list(self, label, owner, field, values):
        if values is not None and not isinstance(values, list):
            self.err(label, owner, f"{field}: リストで書く")

    # ---------- cross-file warnings ----------
    def glossary_wording(self):
        gl = as_list(self.data.get("glossary.yaml"))
        if not gl:
            return
        preferred = sorted({t.get("term") for t in gl if t.get("term")}, key=len, reverse=True)
        for t in gl:
            for kind, words in (("別名", t.get("aliases")), ("使わない語", t.get("avoid"))):
                for w in as_list(words):
                    if not w:
                        continue
                    longer = [p for p in preferred if len(p) > len(w) and w in p]
                    for label, iid, field, text in self.texts:
                        if label == "model/glossary.yaml" and iid == t.get("id"):
                            continue
                        mask = [False] * len(text)
                        for p in longer:
                            for m in re.finditer(re.escape(p), text):
                                for k in range(m.start(), m.end()):
                                    mask[k] = True
                        for m in re.finditer(re.escape(w), text):
                            if not all(mask[m.start():m.end()]):
                                self.warn(label, iid, f"{field} に{kind}「{w}」がある（見出し語「{t.get('term')}」を使う）")
                                break

    def orphans(self):
        used = Counter()

        def walk(o):
            if isinstance(o, dict):
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
            elif isinstance(o, str) and prefix_of(o):
                used[o] += 1

        for name, d in self.data.items():
            walk(d)
        for t in as_list(self.data.get("glossary.yaml")):
            tid = t.get("id")
            if self.stage < 3 or not t.get("term") or used[tid] > 1:   # 1 = its own id field
                continue
            other_text = "\n".join(x[3] for x in self.texts if x[1] != tid)
            if t["term"] not in other_text:
                self.warn("model/glossary.yaml", tid, f"用語「{t.get('term')}」がどこにも使われていない")
        flows = as_list(self.data.get("flows.yaml"))
        if self.stage >= 5 and flows:
            touched, goals, lanes = set(), set(), set()
            for fl in flows:
                goals.update(as_list(fl.get("goals")))
                lanes.update(as_list(fl.get("lanes")))
                for s in as_list(fl.get("steps")):
                    touched.update(as_list(s.get("reads")))
                    touched.update(as_list(s.get("writes")))
            c = self.data.get("concepts.yaml") or {}
            for e in as_list(c.get("entities") if isinstance(c, dict) else []):
                if e.get("id") not in touched:
                    self.warn("model/concepts.yaml", e.get("id"), "どの業務フローの手順からも読み書きされていない")
            ov = self.data.get("overview.yaml") or {}
            if isinstance(ov, dict):
                for g in as_list(ov.get("goals")):
                    if g.get("id") not in goals:
                        self.warn("model/overview.yaml", g.get("id"), "この目標に貢献する業務フローがない")
                for a in as_list(ov.get("actors")):
                    if a.get("id") not in lanes:
                        self.warn("model/overview.yaml", a.get("id"), "どの業務フローのレーンにも出てこない")

    def source_root(self, sid, depth=0):
        s = self.sources.get(sid) or {}
        nxt = s.get("derived_from") or s.get("version_of")
        if nxt and depth < 20 and nxt != sid:
            return self.source_root(nxt, depth + 1)
        return sid

    def grounded_on_inferred(self):
        """basis: grounded says the evidence states the item; refs that are all readings (confidence: inferred) do not."""
        per_file = defaultdict(list)
        for iid, meta in self.items.items():
            item = meta["item"]
            if meta["kind"] in ("source", "evidence", "question") or not isinstance(item, dict):
                continue
            basis = item.get("basis")
            if meta["kind"] == "step":   # a step without its own basis inherits the flow's
                basis = basis or ((self.items.get(iid.rsplit("-", 1)[0]) or {}).get("item") or {}).get("basis")
            evs = [self.evidence.get(r) for r in as_list(item.get("refs"))]
            if basis == "grounded" and evs and all(e and e.get("confidence") == "inferred" for e in evs):
                per_file[meta["file"]].append(iid)
        for f, ids in per_file.items():
            shown = ", ".join(ids[:15]) + (" ほか" if len(ids) > 15 else "")
            self.warn(f, None, f"basis が grounded なのに根拠がすべて推定（confidence: inferred）の項目 {len(ids)} 件: {shown}"
                               "（資料に書かれた根拠を refs に加えるか、basis を inferred にする）")

    def single_source(self):
        per_file = defaultdict(list)
        for iid, meta in self.items.items():
            item = meta["item"]
            if meta["kind"] in ("source", "evidence", "question", "step") or not isinstance(item, dict):
                continue
            refs = as_list(item.get("refs"))
            if not refs:
                continue
            roots = {self.source_root((self.evidence.get(r) or {}).get("source")) for r in refs}
            if len(roots) == 1:
                per_file[meta["file"]].append(iid)
        for f, ids in per_file.items():
            shown = ", ".join(ids[:15]) + (" ほか" if len(ids) > 15 else "")
            self.warn(f, None, f"根拠が単一ソースのみの項目 {len(ids)} 件: {shown}")

    # ---------- evidence baseline ----------
    def baseline_path(self):
        return self.root / "model" / "_baseline.yaml"

    def is_model_item(self, iid):
        meta = self.items.get(iid)
        return bool(meta) and meta["kind"] not in NOT_MODEL and isinstance(meta["item"], dict)

    def status_of(self, iid):
        return self.items[iid]["item"].get("status") if self.is_model_item(iid) else None

    def file_loaded(self, label):
        """Whether this run read that model file (a run at a lower stage does not read the later ones)."""
        return isinstance(label, str) and label.startswith("model/") and self.data.get(label[len("model/"):]) is not None

    def approval_record(self, iid, seed=None):
        """What approving item iid approves: a hash per top-level field (status aside), per step for a flow
        (steps are approved with their flow), and the fingerprint of every evidence record the item cites.
        seed: fingerprints to record instead of the current ones (see write_baseline)."""
        meta = self.items[iid]
        item = meta["item"]
        flow = meta["kind"] == "flow"
        fields = {str(k): content_hash(v) for k, v in item.items() if k not in ("id", "status") and not (flow and k == "steps")}
        rec = {"file": meta["file"], "fields": fields}
        cited = set(self.cites(iid))
        if flow:
            steps = [s for s in as_list(item.get("steps")) if isinstance(s, dict)]
            fields["steps"] = content_hash([s.get("id") for s in steps])   # which steps, in which order
            rec["steps"] = {str(s.get("id")): content_hash({k: v for k, v in s.items() if k not in ("id", "status")})
                            for s in steps}
            for s in steps:
                cited.update(x for x in walk_strings(s) if prefix_of(x) == "EV")
        rec["fields"] = dict(sorted(fields.items()))
        seed = seed or {}
        rec["evidence"] = {e: seed.get(e) or (fingerprint(self.evidence[e]) if e in self.evidence else None)
                           for e in sorted(cited)}
        return rec

    def approval_diff(self, iid, rec):
        """How item iid differs from its approval record: the cited evidence that was corrected or removed,
        the fields and, for a flow, the steps that changed. Only the non-empty ones."""
        now = self.approval_record(iid)

        def part(key):
            return rec.get(key) if isinstance(rec.get(key), dict) else {}
        old_ev, old_fields, old_steps = part("evidence"), part("fields"), part("steps")
        ev = [e for e, fp in now["evidence"].items() if e in old_ev and old_ev[e] != fp]
        fields = sorted(k for k in set(old_fields) | set(now["fields"]) if old_fields.get(k) != now["fields"].get(k))
        steps = []
        if "steps" in now:
            steps = sorted(k for k in set(old_steps) | set(now["steps"]) if old_steps.get(k) != now["steps"].get(k))
            if steps and "steps" in fields:
                fields.remove("steps")   # named step by step instead
        return {k: v for k, v in (("evidence", ev), ("fields", fields), ("steps", steps)) if v}

    def approval_problems(self, ids):
        """Why an ID given to --approve cannot be recorded: [(ID, message)]."""
        out = []
        for iid in ids:
            meta = self.items.get(iid)
            p = prefix_of(iid)
            if meta and meta["kind"] == "step":
                out.append((iid, f"手順はフローごと承認する（{iid.rsplit('-', 1)[0]} を指定する）"))
            elif meta and not self.is_model_item(iid):
                out.append((iid, "モデルの項目ではない"))
            elif not meta and p in OWNER_STAGE and OWNER_STAGE[p] > self.stage:
                out.append((iid, f"ステージ{OWNER_STAGE[p]}の項目（--stage {OWNER_STAGE[p]} 以上で実行する）"))
            elif not meta:
                out.append((iid, "存在しない"))
            elif self.status_of(iid) != "reviewed":
                out.append((iid, f"status が {self.status_of(iid)}（ユーザーが承認したら reviewed にしてから記録する）"))
        return out

    def write_baseline(self, approve=()):
        """Record, after the user's approval at a gate, what the model was approved against: the evidence as a
        whole, and a record per approved item. A reviewed item without a record gets one (first approval); an item
        with a record keeps it until it is named in approve (approved again), so a change found since stays listed
        whatever the stage of this run. Records of draft and retired items are kept, so that approving them again
        shows what changed; the record of an item gone from a file this run read is dropped.
        Returns (IDs recorded now, reviewed items that still differ from their record)."""
        base = getattr(self, "_base", None) or {}
        old = base.get("items")
        # an older baseline has no records per item: record the evidence as it was then, so changes found since stay listed
        seed = base.get("evidence") if base and old is None else None
        records = {iid: rec for iid, rec in (old or {}).items()
                   if isinstance(iid, str) and isinstance(rec, dict)
                   and (self.is_model_item(iid) or not self.file_loaded(rec.get("file")))}
        recorded = []
        for iid in self.items:
            if self.is_model_item(iid) and (iid in approve or (iid not in records and self.status_of(iid) == "reviewed")):
                records[iid] = self.approval_record(iid, None if iid in approve else seed)
                recorded.append(iid)
        data = {"validator_version": VERSION, "stage": self.stage,
                "evidence": {k: fingerprint(self.evidence[k]) for k in sorted(self.evidence)},
                "items": {k: records[k] for k in sorted(records)}}
        with self.baseline_path().open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("# validate.py --baseline: what the user approved the model against (the evidence, and a record per approved item). Do not edit.\n")
            yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)
        pending = [i for i in sorted(records) if self.status_of(i) == "reviewed" and self.approval_diff(i, records[i])]
        return sorted(recorded), pending

    def compare_baseline(self):
        """Compare with model/_baseline.yaml: the evidence added, corrected or removed since the last --baseline
        (at any stage), and every reviewed item with its own approval record. A changed item stays listed until
        --baseline --approve records it again, whatever other --baseline runs happen in between."""
        self._base = None
        p = self.baseline_path()
        if not p.exists():
            return
        label = "model/_baseline.yaml"
        raw = self.load_yaml(p, label)
        raw = raw if isinstance(raw, dict) else {}
        base = raw.get("evidence")
        older = "items" not in raw   # written before records per item existed
        records = {} if older else (raw.get("items") or {})
        if not isinstance(base, dict) or not isinstance(records, dict):
            self.warn(label, None, "読めない（validate.py --baseline で記録し直す）")
            return
        self._base = {"evidence": base, "items": None if older else records}
        if older:
            self.warn(label, None, "項目ごとの承認の記録がない古い形式。根拠の変化だけを比べる（次の --baseline から項目ごとに記録する）")
        now = {k: fingerprint(r) for k, r in self.evidence.items()}
        added = sorted(set(now) - set(base))
        removed = sorted(set(base) - set(now))
        changed = sorted(k for k in set(now) & set(base) if now[k] != base[k])
        touched = set(changed) | set(removed)
        new_src = sorted({ev_source(e) for e in added} - {None})
        direct, by_source = [], []
        for iid, meta in self.items.items():
            if meta["kind"] in ("source", "evidence") or not (touched or new_src):
                continue
            cited = set(self.cites(iid))
            if cited & touched:
                direct.append(iid)
            elif new_src and {ev_source(e) for e in cited} & set(new_src):
                by_source.append(iid)

        # a reviewed item with an approval record is compared with that record
        detail, gone = {}, []
        for iid, rec in records.items():
            if not isinstance(rec, dict):
                continue
            if not self.is_model_item(iid):
                if self.file_loaded(rec.get("file")):
                    gone.append(iid)
            elif self.status_of(iid) == "reviewed":
                d = self.approval_diff(iid, rec)
                if d:
                    detail[iid] = d
        # one without (approved before records per item, or not recorded since): with the evidence as a whole
        in_direct = set(direct)
        for iid in direct + by_source:
            owner = iid.rsplit("-", 1)[0] if self.items[iid]["kind"] == "step" else iid   # a step is reviewed with its flow
            if isinstance(records.get(owner), dict) or self.status_of(owner) != "reviewed":
                continue
            d = detail.setdefault(owner, {})
            cited = set(self.cites(iid))
            if iid in in_direct:
                d["evidence"] = sorted(set(d.get("evidence", [])) | (cited & touched))
            else:
                d["sources"] = sorted(set(d.get("sources", [])) | ({ev_source(e) for e in cited} & set(new_src)))
        rereview = sorted(detail)
        if not (added or removed or changed or rereview or gone):
            return

        def ids(xs):
            return ", ".join(xs[:15]) + (" ほか" if len(xs) > 15 else "")

        def why(iid):
            d, ev = detail[iid], detail[iid].get("evidence", [])
            parts = [f"{k} {'・'.join(v)}" for k, v in (
                ("根拠の訂正", [e for e in ev if e in self.evidence]), ("根拠の削除", [e for e in ev if e not in self.evidence]),
                ("根拠が追加された資料", d.get("sources")), ("変わった手順", d.get("steps")), ("変わった項目", d.get("fields"))) if v]
            return f"{iid}（{'、'.join(parts)}）"
        if added or changed or removed:
            self.warn(label, None, f"前回の基準から根拠が変わった（追加 {len(added)}・訂正 {len(changed)}・削除 {len(removed)} 件）: "
                                   + ids(added + changed + removed))
        if direct:
            self.warn(label, None, f"訂正・削除された根拠を引いている項目 {len(direct)} 件: {ids(sorted(direct))}")
        if by_source:
            self.warn(label, None, f"根拠が追加された資料（{', '.join(new_src)}）を引いている項目 {len(by_source)} 件: {ids(sorted(by_source))}")
        if rereview:
            self.warn(label, None, f"承認済み（reviewed）のまま見直しが必要な項目 {len(rereview)} 件: {ids([why(i) for i in rereview])}"
                                   "（見直してユーザーの承認を得たら --baseline --approve ID で記録し直す）")
        if gone:
            self.warn(label, None, f"承認の記録があるのにファイルから消えた項目 {len(gone)} 件: {ids(sorted(gone))}"
                                   "（ID は消さずに status: retired にする。次の --baseline で記録から外す）")
        self.evidence_changes = {"added": added, "changed": changed, "removed": removed, "sources_added_to": new_src,
                                 "affected": sorted(direct), "affected_by_source": sorted(by_source), "rereview": rereview,
                                 "rereview_detail": {i: detail[i] for i in rereview}}

    # ---------- run ----------
    def run(self):
        try:
            self._run()
        except Exception as e:   # a shape the checks did not expect: one diagnostic line instead of a traceback
            where = traceback.extract_tb(e.__traceback__)[-1]
            self.err("-", None, f"想定外の入力で検証が止まった（{type(e).__name__}: {short(e, 120)}、validate.py {where.lineno} 行）。"
                                "ほかのエラーを直して再実行し、それでも出るなら validate.py の不具合として報告する")

    def _run(self):
        self.load_intake()
        self.load_model()
        self.check_overview()
        self.check_glossary()
        self.check_concepts()
        self.check_domain()
        self.check_flows()
        self.check_functions()
        self.check_ontology()
        self.check_cq()
        # references after every ID is registered
        for f in self.items.values():
            item = f["item"]
            if f["kind"] not in ("source", "evidence", "question", "step") and isinstance(item, dict):
                self.refs(f["file"], item.get("id"), "refs", item.get("refs"), {"EV"})
        self.grounded_on_inferred()
        self.check_questions()
        self.check_overview_refs()
        self.check_glossary_refs()
        self.check_concepts_refs()
        if self.stage >= 4:
            self.check_domain_refs()
        if self.stage >= 5:
            self.check_flows_refs()
            self.check_rule_paths()
        if self.stage >= 6:
            self.check_functions_refs()
        if self.stage >= 7:
            self.check_ontology_refs()
        if self.stage >= 4:
            self.check_rule_use()
        self.check_question_links()
        self.glossary_wording()
        self.orphans()
        self.single_source()
        self.compare_baseline()
        # one line per flow / file instead of one per step, so real problems are not buried
        for fid, no_res, no_asis in self._flow_summaries:
            if no_res:
                self.warn("model/flows.yaml", fid, f"新規・変更の手順のうち resolves（解決する課題）がないもの {len(no_res)} 件: {', '.join(no_res)}")
            if no_asis:
                self.warn("model/flows.yaml", fid, f"変更・継続の手順のうち as_is_refs（現行の根拠）がないもの {len(no_asis)} 件: {', '.join(no_asis)}")
        for f, ids in self._forward.items():
            uniq = sorted(set(ids))
            self.warn(f, None, f"後続ステージで作る予定の ID への参照（前方参照）{len(ids)} 件: {', '.join(uniq[:12])}" + (" ほか" if len(uniq) > 12 else ""))

    def report(self):
        counts = Counter()
        basis = Counter()
        status = Counter()
        for meta in self.items.values():
            if meta["kind"] in ("source", "evidence", "question"):
                counts[meta["kind"]] += 1
                continue
            counts[meta["kind"]] += 1
            it = meta["item"]
            if meta["kind"] == "step":
                continue
            basis[it.get("basis") or "missing"] += 1
            status[it.get("status") or "missing"] += 1
        cq = [q.get("id") for q in as_list(self.data.get("cq.yaml")) if q.get("answerable") is False]
        dom = self.data.get("domain.yaml") or {}
        aggs = [a.get("id") for a in as_list(dom.get("aggregates") if isinstance(dom, dict) else [])
                if a.get("review") == "required"]
        return {
            "validator_version": VERSION,
            "stage": self.stage,
            "errors": len(self.errors),
            "warnings": self.warnings,
            "counts": dict(counts),
            "basis": dict(basis),
            "status": dict(status),
            "unanswerable_cq": cq,
            "cq_cases": getattr(self, "cq_cases", {}),   # per CQ: each case's result (pass | fail | not_evaluated)
            "aggregates_review_required": aggs,
            "evidence_changes": self.evidence_changes,
        }

    def write_report(self):
        (self.root / "model").mkdir(exist_ok=True)
        with (self.root / "model" / "_report.yaml").open("w", encoding="utf-8", newline="\n") as fh:
            yaml.safe_dump(self.report(), fh, allow_unicode=True, sort_keys=False)


def highest_stage(root: Path):
    """The last stage whose files, and the files of every stage before it, exist (0 when none)."""
    done = 0
    for st in range(1, 8):
        if all((root / "model" / name).exists() for s, name in STAGE_FILES if s == st):
            done = st
        else:
            break
    return done


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default="sumidashi")
    ap.add_argument("--stage", type=int, default=7, choices=range(1, 8))
    ap.add_argument("--quiet", action="store_true", help="print errors only")
    ap.add_argument("--baseline", action="store_true", help="record what the user approved at a gate (when there are no errors)")
    ap.add_argument("--approve", action="append", default=[], metavar="ID[,ID...]",
                    help="with --baseline: record these reviewed items again, after the user approved them again")
    args = ap.parse_args()
    approve = sorted({x for a in args.approve for x in re.split(r"[,\s]+", a) if x})
    if approve and not args.baseline:
        ap.error("--approve は --baseline と一緒に使う")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    root = Path(args.root)
    if not root.is_dir():
        sys.exit(f"{root} がない")
    v = Validator(root, args.stage)
    v.run()
    if args.baseline:
        for iid, msg in v.approval_problems(approve):
            v.err("--approve", iid, msg)
    for line in v.errors:
        print(line)
    if not args.quiet:
        for line in v.warnings:
            print(line)
    v.write_report()
    if args.baseline:
        if v.errors:
            print("エラーがあるので承認の基準（model/_baseline.yaml）は記録しない")
        else:
            recorded, pending = v.write_baseline(set(approve))
            print(f"承認の基準を記録した: {root / 'model' / '_baseline.yaml'}（根拠 {len(v.evidence)} 件、"
                  f"承認を記録した項目 {len(recorded)} 件" + (f"、うち再承認 {', '.join(approve)}）" if approve else "）"))
            if pending:
                print(f"見直し待ちのまま残した項目 {len(pending)} 件: {', '.join(pending)}"
                      "（ユーザーの承認を得たら --baseline --approve ID で記録する）")
    print(f"stage {args.stage}: errors {len(v.errors)}, warnings {len(v.warnings)}")
    sys.exit(1 if v.errors else 0)


if __name__ == "__main__":
    main()
