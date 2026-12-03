#!/usr/bin/env python3
"""Validate the blueprint model against references/schema.md.

Usage: python validate.py [BLUEPRINT_DIR] [--stage N] [--quiet]

Prints one line per problem: LEVEL file: ID: message
Writes BLUEPRINT_DIR/model/_report.yaml. Exit code 1 when there are errors.
Requires PyYAML only.
"""
import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

VERSION = "2.0.0"

ID_PATTERNS = [
    ("STEP", r"^BF-\d{2,}-S\d{2,}$"),
    ("EV", r"^EV-(\d{3,}|USER)-\d{4,}$"),
    ("S", r"^S-(\d{3,}|USER)$"),
    ("Q", r"^Q-\d{3,}$"), ("A", r"^A-\d{3,}$"), ("C", r"^C-\d{3,}$"),
    ("PR", r"^PR-\d{2,}$"), ("G", r"^G-\d{2,}$"), ("AC", r"^AC-\d{2,}$"),
    ("XS", r"^XS-\d{2,}$"), ("T", r"^T-\d{3,}$"), ("E", r"^E-\d{3,}$"),
    ("R", r"^R-\d{3,}$"), ("BC", r"^BC-\d{2,}$"), ("CM", r"^CM-\d{2,}$"),
    ("AG", r"^AG-\d{2,}$"), ("DE", r"^DE-\d{3,}$"), ("PL", r"^PL-\d{2,}$"),
    ("BF", r"^BF-\d{2,}$"), ("F", r"^F-\d{3,}$"), ("OT", r"^OT-\d{3,}$"),
    ("LT", r"^LT-\d{3,}$"), ("AT", r"^AT-\d{3,}$"), ("CQ", r"^CQ-\d{3,}$"),
]
ID_RE = [(p, re.compile(r)) for p, r in ID_PATTERNS]
OWNER_STAGE = {
    "S": 0, "EV": 0, "Q": 0, "A": 0, "C": 0,
    "PR": 1, "G": 1, "AC": 1, "XS": 1, "T": 2, "E": 3, "R": 3,
    "BC": 4, "CM": 4, "AG": 4, "DE": 4, "PL": 4, "BF": 5, "STEP": 5,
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

    # ---------- reporting ----------
    def err(self, f, i, msg):
        self.errors.append(f"ERROR {f}: {i or '-'}: {msg}")

    def warn(self, f, i, msg):
        self.warnings.append(f"WARN  {f}: {i or '-'}: {msg}")

    # ---------- loading ----------
    def load_yaml(self, path: Path, label: str):
        try:
            with path.open(encoding="utf-8") as fh:
                return yaml.safe_load(fh)
        except yaml.YAMLError as e:
            self.err(label, None, f"YAML を解析できない: {str(e).splitlines()[0]}")
        except OSError as e:
            self.err(label, None, f"読めない: {e}")
        return None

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

    def load_intake(self):
        src = self.root / "sources" / "index.yaml"
        if src.exists():
            for s in as_list(self.load_yaml(src, "sources/index.yaml")):
                if isinstance(s, dict) and s.get("id"):
                    self.sources[s["id"]] = s
                    self.register(s["id"], "source", "sources/index.yaml", s)
        else:
            self.warn("sources/index.yaml", None, "ファイルがない（blueprint-intake 未実施）")
        evdir = self.root / "evidence"
        if evdir.exists():
            for p in sorted(evdir.glob("*.yaml")):
                if p.name.startswith("_"):
                    continue
                label = f"evidence/{p.name}"
                for r in as_list(self.load_yaml(p, label)):
                    if isinstance(r, dict) and r.get("id"):
                        self.evidence[r["id"]] = r
                        self.register(r["id"], "evidence", label, r)
        q = self.root / "questions.yaml"
        if q.exists():
            self.questions = [x for x in as_list(self.load_yaml(q, "questions.yaml")) if isinstance(x, dict)]
            for x in self.questions:
                if x.get("id"):
                    self.register(x["id"], "question", "questions.yaml", x)

    def load_model(self):
        mdir = self.root / "model"
        for st, name in STAGE_FILES:
            p = mdir / name
            if st > self.stage:
                continue   # later stages are neither checked nor used as reference targets
            if not p.exists():
                self.err(f"model/{name}", None, f"ステージ{st}のファイルがない")
                continue
            self.data[name] = self.load_yaml(p, f"model/{name}")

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
        if v not in allowed:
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
            if p in ("A", "C"):
                self.require(label, iid, q, ["recommendation"])
            self.refs(label, iid, "evidence", q.get("evidence"), {"EV"})
            if q.get("status") == "answered":
                self.require(label, iid, q, ["answer", "answered_by", "answered_at", "answer_evidence"])
                if q.get("answer_evidence"):
                    if self.ref(label, iid, "answer_evidence", q["answer_evidence"], {"EV"}):
                        if not str(q["answer_evidence"]).startswith("EV-USER-"):
                            self.err(label, iid, "answer_evidence は S-USER の記録（EV-USER-####）にする")
            if q.get("cq"):
                self.ref(label, iid, "cq", q["cq"], {"CQ"})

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
            for tr in as_list(e.get("transitions")):
                for k in ("from", "to"):
                    v = tr.get(k)
                    if v is None and k == "from":
                        continue
                    if v not in states:
                        self.err(label, iid, f"transitions の {k}「{v}」が states にない")
        for r in as_list(d.get("relationships")):
            iid = self.common(label, r, "relationship")
            self.require(label, iid, r, ["from", "to", "verb"])
            self.enum(label, iid, r, "cardinality", {"1:1", "1:N", "N:1", "N:M"})
            opt = r.get("optional")
            if not isinstance(opt, dict) or set(opt) != {"from", "to"}:
                self.err(label, iid, "optional は {from: bool, to: bool} で書く")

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
                if not isinstance(inv, dict) or not inv.get("statement"):
                    self.err(label, iid, "invariants の各要素は {statement, refs} で書く")
                else:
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
            for e in [a.get("root")] + as_list(a.get("members")):
                if e in owner and a.get("context") not in owner[e]:
                    self.warn(label, iid, f"{e} は集約のコンテキスト {a.get('context')} に属していない")
        for e in as_list(d.get("events")):
            iid = e.get("id")
            self.ref(label, iid, "raised_by", e.get("raised_by"), {"AG", "STEP", "F"})
            self.refs(label, iid, "consumers", e.get("consumers"), {"PL", "BC", "XS"})
        for p in as_list(d.get("policies")):
            iid = p.get("id")
            self.ref(label, iid, "when", p.get("when"), {"DE"})
            if p.get("action"):
                self.ref(label, iid, "action", p["action"], {"F", "AT"})
            if p.get("context"):
                self.ref(label, iid, "context", p["context"], {"BC"})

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
                self.refs(label, sid, "refs", s.get("refs"), {"EV"})
                if s.get("event"):
                    self.ref(label, sid, "event", s["event"], {"DE"})
                elif s.get("type") == "event":
                    self.err(label, sid, "type: event の手順には event（DE）が必要")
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
            if fl.get("start") in steps:
                seen, todo = set(), [fl["start"]]
                while todo:
                    cur = todo.pop()
                    if cur in seen:
                        continue
                    seen.add(cur)
                    todo.extend(edges.get(cur, []))
                for sid in steps:
                    if sid not in seen:
                        self.err(label, sid, "start から到達できない")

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
        for a in as_list(d.get("action_types")):
            iid = a.get("id")
            self.ref(label, iid, "function", a.get("function"), {"F"})
            self.refs(label, iid, "actors", a.get("actors"), {"AC"})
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
            self.warn(label, None, f"データを書き込む機能にアクション型がない {len(no_action)} 件: {', '.join(no_action)}"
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

    def check_cq(self):
        d = self.data.get("cq.yaml")
        if d is None:
            return
        label = "model/cq.yaml"
        onto = self.data.get("ontology.yaml") or {}
        lts = {lt.get("id"): lt for lt in as_list(onto.get("link_types") if isinstance(onto, dict) else [])}
        items = as_list(d)
        if not 10 <= len(items) <= 30:
            self.warn(label, None, f"コンピテンシー質問が {len(items)} 件（目安は 10〜30 件）")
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
        used = {v for q in items if q.get("answerable") for i, v in enumerate(as_list(q.get("path"))) if i % 2 == 0}
        ots = [o for o in as_list(onto.get("object_types") if isinstance(onto, dict) else []) if o.get("status") != "retired"]
        unseen = [f'{o.get("id")} {o.get("name")}' for o in ots if o.get("id") not in used]
        if ots and unseen:
            self.warn(label, None, f"どの質問の経路にも出てこないオブジェクト型 {len(unseen)} 件: {'、'.join(unseen)}"
                                   "（問うべき質問が抜けていないか、要らない型でないかを確かめる）")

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

    # ---------- run ----------
    def run(self):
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
        self.check_questions()
        self.check_overview_refs()
        self.check_glossary_refs()
        self.check_concepts_refs()
        if self.stage >= 4:
            self.check_domain_refs()
        if self.stage >= 5:
            self.check_flows_refs()
        if self.stage >= 6:
            self.check_functions_refs()
        if self.stage >= 7:
            self.check_ontology_refs()
        self.glossary_wording()
        self.orphans()
        self.single_source()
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
            basis[it.get("basis", "missing")] += 1
            status[it.get("status", "missing")] += 1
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
            "aggregates_review_required": aggs,
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default="blueprint")
    ap.add_argument("--stage", type=int, default=7, choices=range(1, 8))
    ap.add_argument("--quiet", action="store_true", help="print errors only")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    root = Path(args.root)
    if not root.is_dir():
        sys.exit(f"{root} がない")
    v = Validator(root, args.stage)
    v.run()
    for line in v.errors:
        print(line)
    if not args.quiet:
        for line in v.warnings:
            print(line)
    rep = v.report()
    (root / "model").mkdir(exist_ok=True)
    with (root / "model" / "_report.yaml").open("w", encoding="utf-8") as fh:
        yaml.safe_dump(rep, fh, allow_unicode=True, sort_keys=False)
    print(f"stage {args.stage}: errors {len(v.errors)}, warnings {len(v.warnings)}")
    sys.exit(1 if v.errors else 0)


if __name__ == "__main__":
    main()
