#!/usr/bin/env python3
"""Build the sumidashi HTML site from sumidashi/model/*.yaml.

Usage: python build.py [SUMIDASHI_DIR] [--stage N] [--date YYYY-MM-DD] [--redact-quotes] [--share] [--link-sources]

- Validates first, with validate.py (next to this file, or in the sumidashi-modeling skill beside
  this one), up to --stage or else the last stage whose files all exist. Any validation error: no build.
  Without --stage, a file of a later stage next to a missing one stops the build: add the missing
  file, or pass --stage N for an intended partial build.
- Renders the YAML exactly as validate.py loaded and type-checked it; nothing is read a second time.
- Every page is static HTML and every diagram is static SVG drawn by diagrams.py, so the site
  reads, prints and searches (Ctrl+F) without JavaScript. site.js adds search, hover cards,
  filters, sorting, diagram zoom/pan/fullscreen and highlighting.
- Works from file:// and offline; no external libraries.
- Output: SUMIDASHI_DIR/site/ (pages, assets/, exports/, _lint.txt, _lint_text.md). The site is
  written to site.new/ and replaces site/ only after the link check passes; on failure site/ is
  left as it was and the failed output stays in site.new/ for a look.
- Exit code 1 on validation errors, broken links, duplicate ids or (with --link-sources) missing source files.
- --share: for a site that leaves the team. Written to site-share/ (never over site/). Withholds
  every quote and, for restricted sources and the sources derived from them, everything but their
  IDs (sources and evidence views, search); no _lint files. Model text is not scrubbed: the build
  warns which items rest only on restricted sources.
- Deterministic: the same YAML and the same --date give byte-identical output.
Requires PyYAML only. diagrams.py must sit next to this file.
"""
import argparse
import csv
import datetime as dt
import html
import importlib.util
import io
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import diagrams as D  # noqa: E402

VERSION = "3.3.0"
VALIDATOR_MIN = (2, 3, 0)   # build reads profile, narrative and the model from the Validator
STAGE_NAME = {1: "システム概要", 2: "用語集", 3: "概念データモデル", 4: "ドメインモデル", 5: "業務フロー", 6: "機能一覧", 7: "オントロジー"}
PAGE_STAGE = {"glossary.html": 2, "data-model.html": 3, "domain-model.html": 4, "flows.html": 5, "changes.html": 5,
              "functions.html": 6, "ontology.html": 7}


def load_validator():
    """validate.py from sumidashi-modeling: copied next to this file, or in the skill beside this one."""
    for p in (HERE / "validate.py", HERE.parent.parent / "sumidashi-modeling" / "scripts" / "validate.py"):
        if p.exists():
            spec = importlib.util.spec_from_file_location("sumidashi_validate", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            have = tuple(int(x) for x in re.findall(r"\d+", getattr(mod, "VERSION", "0"))[:3])
            if have < VALIDATOR_MIN or not hasattr(mod, "highest_stage"):
                sys.exit(f"{p} が古い（{getattr(mod, 'VERSION', '?')}）。sumidashi-modeling の scripts/validate.py をコピーし直す")
            return mod
    sys.exit("validate.py が見つからない。sumidashi-modeling の scripts/validate.py を build.py の隣にコピーする")

NAV = [
    ("概要", [("index.html", "システム概要"), ("actors.html", "利用者別ビュー"), ("changes.html", "変わること")]),
    ("ことばとデータ", [("glossary.html", "用語集"), ("data-model.html", "概念データモデル"),
                  ("domain-model.html", "ドメインモデル"), ("ontology.html", "オントロジー")]),
    ("業務と機能", [("flows.html", "ToBe業務フロー"), ("functions.html", "機能一覧")]),
    ("横断", [("traceability.html", "トレーサビリティ"), ("issues.html", "未決事項・前提"), ("sources.html", "根拠資料")]),
]
PAGES = [(f, t) for _, ps in NAV for f, t in ps]
GROUP_OF = {f: g for g, ps in NAV for f, _ in ps}

ID_RE = re.compile(r"^(BF-\d{2,}-S\d{2,}|EV-(?:\d{3,}|USER)-\d{4,}|S-(?:\d{3,}|USER)|[QAC]-\d{3,}|"
                   r"(?:PR|G|AC|XS|BC|CM|AG|PL|BF)-\d{2,}|(?:T|E|R|DE|BR|F|OT|LT|AT|CQ)-\d{3,})$")
PAGE_OF = {
    "PR": "index.html", "G": "index.html", "AC": "actors.html", "XS": "actors.html",
    "T": "glossary.html", "E": "data-model.html", "R": "data-model.html",
    "BC": "domain-model.html", "CM": "domain-model.html", "AG": "domain-model.html",
    "DE": "domain-model.html", "PL": "domain-model.html", "BR": "domain-model.html", "BF": "flows.html", "STEP": "flows.html",
    "F": "functions.html", "OT": "ontology.html", "LT": "ontology.html", "AT": "ontology.html",
    "CQ": "ontology.html", "S": "sources.html", "EV": "sources.html",
    "Q": "issues.html", "A": "issues.html", "C": "issues.html",
}
KIND_LABEL = {
    "problem": "課題", "goal": "目標", "actor": "アクター", "xs": "外部システム", "term": "用語",
    "entity": "エンティティ", "rel": "関連", "context": "コンテキスト", "cmap": "コンテキスト間の関係",
    "agg": "集約", "event": "ドメインイベント", "policy": "ポリシー", "rule": "業務ルール", "flow": "業務フロー",
    "step": "業務フローの手順", "function": "機能", "ot": "オブジェクト型", "lt": "リンク型",
    "at": "アクション型", "cq": "コンピテンシー質問", "question": "未決事項", "source": "根拠資料",
    "evidence": "根拠",
}
L = {
    "basis": {"grounded": "根拠あり", "inferred": "推定", "proposed": "提案"},
    "status": {"draft": "下書き", "reviewed": "レビュー済", "retired": "廃止"},
    "ekind": {"resource": "リソース", "event": "イベント"},
    "change": {"new": "新規", "changed": "変更", "kept": "継続", "removed": "廃止"},
    "steptype": {"task": "作業", "system": "システム処理", "decision": "判断", "event": "イベント", "wait": "待ち"},
    "via": {"system": "システム", "manual": "手作業", "paper": "紙"},
    "ftype": {"screen": "画面", "batch": "バッチ", "report": "帳票", "interface": "連携", "api": "API", "other": "その他"},
    "priority": {"must": "必須", "should": "推奨", "could": "任意"},
    "class": {"core": "コア", "supporting": "支援", "generic": "汎用"},
    "relation": {"customer-supplier": "顧客・供給者", "conformist": "順応者", "anticorruption-layer": "腐敗防止層",
                 "shared-kernel": "共有カーネル", "published-language": "公表された言語", "partnership": "パートナーシップ"},
    "qtype": {"question": "質問", "assumption": "前提", "conflict": "矛盾"},
    "qstatus": {"open": "未決", "answered": "回答済", "assumed": "仮定で進行", "closed": "完了"},
    "severity": {"blocking": "要回答", "expected": "想定内"},
    "akind": {"person": "人", "organization": "組織", "system-role": "システム上の役割"},
    "direction": {"in": "受信", "out": "送信", "both": "双方向"},
    "skind": {"document": "文書", "spreadsheet": "表計算", "slide": "スライド", "code": "コード", "schema": "スキーマ",
              "data": "データ", "requirement": "要件", "notes": "メモ", "image": "画像", "diagram": "図", "other": "その他"},
    "tense": {"as-is": "現行", "to-be": "将来", "mixed": "混在", "unknown": "不明"},
    "evkind": {"term": "用語", "actor": "アクター", "external-system": "外部システム", "entity": "エンティティ",
               "attribute": "属性", "relationship": "関連", "state": "状態", "rule": "ルール", "event": "出来事",
               "task": "作業", "function": "機能", "screen": "画面", "report": "帳票", "interface": "連携",
               "pain": "課題", "goal": "目標", "constraint": "制約", "nfr": "非機能", "volume": "量", "decision": "決定"},
}
GOJUON = [("あ", "あいうえおぁぃぅぇぉゔ"), ("か", "かきくけこがぎぐげご"), ("さ", "さしすせそざじずぜぞ"),
          ("た", "たちつてとだぢづでどっ"), ("な", "なにぬねの"), ("は", "はひふへほばびぶべぼぱぴぷぺぽ"),
          ("ま", "まみむめも"), ("や", "やゆよゃゅょ"), ("ら", "らりるれろ"), ("わ", "わゐゑをんゎ")]
LINT_RULES = [
    ("冗長表現", re.compile(r"することができ|することが可能|を行うことができ")),
    ("翻訳調の助詞", re.compile(r"において|に関して|に対して|に関する")),
    ("自明な主語", re.compile(r"本システムは|それは|私たちは")),
    # この・その・あの・どの・もの の「の」は助詞ではないので数えない
    ("「の」の連続", re.compile(r"[^。、・の\s]{1,12}(?<![こそあども])の[^。、・の\s]{1,12}(?<![こそあども])の[^。、・の\s]{1,12}(?<![こそあども])の")),
    ("曖昧な推量", re.compile(r"と考えられる|と言える|と思われる")),
    ("前置きの定型句", re.compile(r"以下の通り|以下に示")),
    ("文中のダッシュ・コロン", re.compile(r"——|―|(?<=[^\s\d])：(?=\S)")),
    ("抽象的な形容", re.compile(r"重要な|効果的な|シームレスな|包括的な|最適な")),
    ("カタカナ語", re.compile(r"ソリューション|ケイパビリティ|アセット|レバレッジ|エンパワー")),
    ("定型の対比", re.compile(r"ではなく")),
    ("長音の省略", re.compile(r"(ユーザ|サーバ|コンピュータ|プリンタ|フォルダ)(?!ー)")),
    ("ひらがなで書く語", re.compile(r"及び|又は|但し|全て|出来る|出来な")),
    ("和欧間の空白", re.compile(r"[\u3040-\u30ff\u4e00-\u9fff] [A-Za-z0-9]|[A-Za-z0-9] [\u3040-\u30ff\u4e00-\u9fff]")),
    ("半角の句読点・括弧", re.compile(r"[\u3040-\u30ff\u4e00-\u9fff][,()]|[,()][\u3040-\u30ff\u4e00-\u9fff]")),
    ("強調・装飾", re.compile(r"\*\*|[\U0001F300-\U0001FAFF]")),
]


def as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def write_text(path, text):
    """Path.write_text(newline=) needs Python 3.10; this works on 3.9 and always writes LF."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def esc(v):
    return html.escape("" if v is None else str(v), quote=True)


def prefix_of(i):
    if not isinstance(i, str) or not ID_RE.match(i):
        return None
    if re.match(r"^BF-\d+-S\d+$", i):
        return "STEP"
    return i.split("-")[0]


def pct(a, b):
    return 0 if not b else round(a * 100 / b)


class Site:
    def __init__(self, root: Path, args):
        self.root, self.args = root, args
        self.share = bool(getattr(args, "share", False))
        # a --share build has its own folder, so the internal and the shared site never overwrite each other
        self.final = root / ("site-share" if self.share else "site")   # replaced only after the link check passes
        self.out = root / (self.final.name + ".new")                    # where this build writes
        self.redact = bool(args.redact_quotes) or self.share
        self.stage = 7
        self.report = {}
        self.items = {}
        self.back = defaultdict(set)
        self.texts = []
        self.toc = []

    # ================================================================ loading
    def y(self, rel, default=None):
        """A file as validate.py loaded and type-checked it: the model files of the validated stages (later
        ones are left out of this build), model/narrative.yaml and profile.yaml. Never read a second time,
        so the site shows only what the validator saw."""
        d = self.v.data.get(rel.split("/")[-1])
        return default if d is None else d

    def load(self):
        self.profile = self.y("profile.yaml", {}) or {}
        self.ov = self.y("model/overview.yaml", {}) or {}
        self.gl = as_list(self.y("model/glossary.yaml", []))
        c = self.y("model/concepts.yaml", {}) or {}
        self.ents, self.rels = as_list(c.get("entities")), as_list(c.get("relationships"))
        d = self.y("model/domain.yaml", {}) or {}
        self.ctxs, self.cmap = as_list(d.get("contexts")), as_list(d.get("context_map"))
        self.aggs, self.events, self.policies = as_list(d.get("aggregates")), as_list(d.get("events")), as_list(d.get("policies"))
        self.rules = as_list(d.get("rules"))
        self.flows = as_list(self.y("model/flows.yaml", []))
        self.fns = as_list(self.y("model/functions.yaml", []))
        o = self.y("model/ontology.yaml", {}) or {}
        self.ots, self.lts, self.ats = as_list(o.get("object_types")), as_list(o.get("link_types")), as_list(o.get("action_types"))
        self.cqs = as_list(self.y("model/cq.yaml", []))
        self.narr = (self.y("model/narrative.yaml", {}) or {}).get("pages", {}) or {}
        self.questions = list(self.v.questions)
        self.sources = list(self.v.sources.values())
        self.evidence = defaultdict(list)   # per source: evidence files by name, records in file order
        for r in self.v.evidence.values():
            self.evidence[r.get("source")].append(r)
        self.style = self.profile.get("style", "dearu")
        self.system = self.profile.get("system_name") or "システム"

        def reg(kind, items):
            for it in items:
                if isinstance(it, dict) and it.get("id"):
                    self.items[it["id"]] = (kind, it)

        reg("problem", as_list(self.ov.get("problems")))
        reg("goal", as_list(self.ov.get("goals")))
        reg("actor", as_list(self.ov.get("actors")))
        reg("xs", as_list(self.ov.get("external_systems")))
        reg("term", self.gl)
        reg("entity", self.ents)
        reg("rel", self.rels)
        reg("context", self.ctxs)
        reg("cmap", self.cmap)
        reg("agg", self.aggs)
        reg("event", self.events)
        reg("policy", self.policies)
        reg("rule", self.rules)
        reg("flow", self.flows)
        for fl in self.flows:
            reg("step", as_list(fl.get("steps")))
        reg("function", self.fns)
        reg("ot", self.ots)
        reg("lt", self.lts)
        reg("at", self.ats)
        reg("cq", self.cqs)
        reg("question", self.questions)
        reg("source", self.sources)
        for rs in self.evidence.values():
            reg("evidence", rs)
        for iid, (kind, it) in self.items.items():
            if kind in ("source", "evidence"):
                continue
            for ref in self.walk_ids(it):
                if ref != iid and ref in self.items:
                    self.back[ref].add(iid)
        # derived indexes
        self.ent_ctx = {e: c.get("id") for c in self.ctxs for e in as_list(c.get("entities"))}
        # restricted sources, and every source derived from one or a version of one
        by_id = {s.get("id"): s for s in self.sources}

        def withheld(sid, depth=0):
            s = by_id.get(sid) or {}
            if s.get("sensitivity") == "restricted":
                return True
            return any(s.get(f) and s[f] != sid and depth < 20 and withheld(s[f], depth + 1) for f in ("derived_from", "version_of"))
        self.restricted = {sid for sid in by_id if withheld(sid)}
        self.flow_of = {}
        self.lane_steps = defaultdict(list)
        self.fn_steps = defaultdict(list)
        self.ent_read, self.ent_write = defaultdict(list), defaultdict(list)
        for fl in self.flows:
            for s in as_list(fl.get("steps")):
                self.flow_of[s.get("id")] = fl
                self.lane_steps[s.get("lane")].append((fl, s))
                if s.get("function"):
                    self.fn_steps[s["function"]].append(s)
                for e in as_list(s.get("reads")):
                    self.ent_read[e].append(s)
                for e in as_list(s.get("writes")):
                    self.ent_write[e].append(s)
        self.ot_of = {o.get("entity"): o for o in self.ots}
        self.lanes_name = {a.get("id"): a.get("name") for a in as_list(self.ov.get("actors")) + as_list(self.ov.get("external_systems"))}
        self.lanes_name["SYS"] = self.system

    def walk_ids(self, o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "id":
                    continue
                if k == "steps" and isinstance(v, list) and v and isinstance(v[0], dict):
                    continue
                if isinstance(k, str) and prefix_of(k):
                    yield k
                yield from self.walk_ids(v)
        elif isinstance(o, list):
            for v in o:
                yield from self.walk_ids(v)
        elif isinstance(o, str) and prefix_of(o):
            yield o

    # ================================================================ glossary auto-link
    def build_autolinker(self):
        by_term = defaultdict(list)
        for t in self.gl:
            if t.get("term") and t.get("status") != "retired":
                by_term[t["term"]].append(t)
        self.term_index = dict(by_term)
        self.first = defaultdict(list)
        for t in sorted(self.term_index, key=len, reverse=True):
            self.first[t[0]].append(t)

    def autolink(self, text, linked=None, ctx=None, self_id=None):
        if text is None or text == "":
            return ""
        linked = set() if linked is None else linked
        s, out, i = str(text), [], 0
        while i < len(s):
            hit = next((t for t in self.first.get(s[i], ()) if s.startswith(t, i)), None)
            if not hit:
                out.append(esc(s[i]))
                i += 1
                continue
            cands = self.term_index[hit]
            t = cands[0] if len(cands) == 1 else next((c for c in cands if ctx and c.get("context") == ctx), None)
            if t and t.get("id") != self_id and t["id"] not in linked:
                linked.add(t["id"])
                out.append(f'<a class="term" href="glossary.html#{esc(t["id"])}" data-id="{esc(t["id"])}">{esc(hit)}</a>')
            else:
                out.append(esc(hit))
            i += len(hit)
        return "".join(out)

    def note(self, where, text):
        if isinstance(text, str) and text.strip():
            self.texts.append((where, text))
        return text

    # ================================================================ small html helpers
    def source_of(self, i):
        kind, it = self.items.get(i, (None, {}))
        return i if kind == "source" else it.get("source") if kind == "evidence" else None

    def secret(self, i):
        """In a --share build, a restricted source or one of its evidence records: only its ID is shown."""
        return self.share and self.source_of(i) in self.restricted

    def name_of(self, i):
        if i == "SYS":
            return self.system
        kind, it = self.items.get(i, (None, {}))
        if self.secret(i):
            return None
        if kind == "term":
            return f"{it.get('term')}（{it['qualifier']}）" if it.get("qualifier") else it.get("term")
        if kind == "step":
            return it.get("action")
        if kind == "evidence":
            return it.get("statement")
        if kind == "cq":
            return it.get("question")
        if kind == "question":
            return it.get("topic")
        if kind == "source":
            return it.get("path")
        return it.get("name") or it.get("statement") or i

    def href(self, i):
        p = prefix_of(i)
        return f"{PAGE_OF[p]}#{i}" if p and i in self.items else None

    def ref(self, i, show_name=True, cls=""):
        """A reference chip: ID plus name, with a hover card."""
        if i == "SYS":
            return f'<span class="ref sys"><span class="ref-t">{esc(self.system)}</span></span>'
        h = self.href(i)
        name = self.name_of(i) if show_name else None
        inner = f'<span class="ref-id">{esc(i)}</span>' + (f'<span class="ref-t">{esc(name)}</span>' if name and name != i else "")
        if not h:
            return f'<span class="ref missing" title="未定義のID">{inner}</span>'
        return f'<a class="ref {cls}" href="{h}" data-id="{esc(i)}">{inner}</a>'

    def refs(self, ids, show_name=True, empty="なし"):
        ids = [i for i in as_list(ids) if i]
        if not ids:
            return f'<span class="none">{esc(empty)}</span>'
        return '<span class="refs">' + "".join(self.ref(i, show_name) for i in ids) + "</span>"

    def prop_ref(self, ref):
        """OT-005.数量 as the object type chip and the property name."""
        m = re.match(r"^(OT-\d{3,})\.(.+)$", str(ref or ""))
        if not m:
            return esc(ref)
        return f'{self.ref(m.group(1))}の<b>{esc(m.group(2))}</b>'

    def evref(self, e):
        h = self.href(e)
        if not h:
            return f'<span class="ev missing">{esc(e)}</span>'
        return f'<a class="ev" href="{h}" data-id="{esc(e)}">{esc(e)}</a>'

    def evrefs(self, ids):
        return '<span class="evs">' + "".join(self.evref(e) for e in as_list(ids)) + "</span>" if ids else ""

    def ev_quotes(self, ids, limit=None):
        """Evidence shown inline as quoted statements: the reader sees why without clicking."""
        out = []
        for e in as_list(ids)[:limit]:
            r = self.items.get(e, (None, {}))[1]
            if not r:
                out.append(f"<li>{self.evref(e)}</li>")
                continue
            if self.secret(e):
                out.append(f'<li><p class="muted">非公開の資料にある根拠。内容は伏せている。</p><cite>{self.evref(e)}'
                           f'<span>{esc(L["tense"].get(r.get("tense"), ""))}</span></cite></li>')
                continue
            src = self.items.get(r.get("source"), (None, {}))[1]
            out.append(f'<li><p>{esc(r.get("statement"))}</p><cite>{self.evref(e)}'
                       f'<span>{esc(L["tense"].get(r.get("tense"), ""))}・{esc(src.get("path", r.get("source")))}・{esc(r.get("locator"))}</span></cite></li>')
        return '<ul class="evq">' + "".join(out) + "</ul>" if out else ""

    def badge(self, basis):
        if not basis:
            return ""
        return f'<span class="badge b-{esc(basis)}" title="根拠の種類">{esc(L["basis"].get(basis, basis))}</span>'

    def status_badge(self, st):
        if st in (None, "draft"):
            return ""
        return f'<span class="badge s-{esc(st)}">{esc(L["status"].get(st, st))}</span>'

    def tag(self, group, v):
        if v in (None, ""):
            return ""
        return f'<span class="tag t-{esc(group)} t-{esc(group)}-{esc(v)}">{esc(L.get(group, {}).get(v, v))}</span>'

    def crud(self, letters):
        return '<span class="crud">' + "".join(f'<b class="cr-{c}">{c}</b>' for c in "CRUD" if c in str(letters)) + "</span>"

    def table(self, head, rows, cls="", sortable=True, filter_id=None):
        th = "".join(f"<th>{h}</th>" for h in head)
        trs = []
        for r in rows:
            attrs = ""
            if isinstance(r, tuple):
                r, attrs = r
            trs.append(f"<tr{(' ' + attrs) if attrs else ''}>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
        s = ' data-sortable="1"' if sortable else ""
        fid = f' id="{filter_id}"' if filter_id else ""
        return f'<div class="tablewrap"{fid}><table class="{cls}"{s}><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'

    def kpis(self, tiles):
        out = []
        for t in tiles:
            n, label, sub, href = t[:4]
            tone = t[4] if len(t) > 4 else ""
            inner = f'<span class="kpi-n">{esc(n)}</span><span class="kpi-l">{esc(label)}</span>' + (f'<span class="kpi-s">{esc(sub)}</span>' if sub else "")
            out.append(f'<a class="kpi {tone}" href="{href}">{inner}</a>' if href else f'<div class="kpi {tone}">{inner}</div>')
        return '<div class="kpis">' + "".join(out) + "</div>"

    def stack(self, parts, legend=True):
        total = sum(v for v, _, _ in parts) or 1
        segs = "".join(f'<span class="seg {c}" style="width:{v * 100 / total:.1f}%" title="{esc(l)} {v}"></span>' for v, c, l in parts if v)
        lg = "".join(f'<span class="lg"><i class="sw {c}"></i>{esc(l)} <b>{v}</b></span>' for v, c, l in parts) if legend else ""
        return f'<div class="stack"><div class="bar">{segs}</div>' + (f'<div class="legend">{lg}</div>' if lg else "") + "</div>"

    def basis_parts(self, items):
        c = Counter(it.get("basis") for it in items)
        return [(c["grounded"], "b-grounded", "根拠あり"), (c["inferred"], "b-inferred", "推定"), (c["proposed"], "b-proposed", "提案")]

    def figure(self, svg, caption="", legend="", alt=None, alt_title="表で見る"):
        tools = ('<div class="dg-tools" role="toolbar" aria-label="図の操作">'
                 '<button type="button" data-dg="out" title="縮小">－</button><button type="button" data-dg="fit" title="幅に合わせる">全体</button>'
                 '<button type="button" data-dg="in" title="拡大">＋</button><button type="button" data-dg="full" title="全画面で見る">全画面</button>'
                 '<button type="button" data-dg="save" title="SVGファイルで保存">保存</button></div>')
        cap = f'<figcaption><span class="cap">{caption}</span>{legend}</figcaption>' if (caption or legend) else ""
        alt_html = f'<details class="alt"><summary>{esc(alt_title)}</summary>{alt}</details>' if alt else ""
        return f'<figure class="dg-frame">{tools}<div class="dg-view">{svg}</div>{cap}{alt_html}</figure>'

    def legend(self, items):
        return '<span class="dg-legend">' + "".join(f'<span class="lg"><i class="sw {c}"></i>{esc(t)}</span>' for c, t in items) + "</span>"

    def section(self, anchor, title, inner, lead=None):
        self.toc.append((anchor, title))
        ld = f'<p class="sec-lead">{lead}</p>' if lead else ""
        return f'<section class="sec" id="{esc(anchor)}"><h2>{esc(title)}</h2>{ld}{inner}</section>'

    def card(self, it, title, body, cls="", aside="", kicker=None, attrs=""):
        iid = it.get("id")
        basis, st = it.get("basis", ""), it.get("status", "draft")
        k = kicker if kicker is not None else KIND_LABEL.get(self.items.get(iid, ("", {}))[0], "")
        parts = []
        if it.get("refs"):
            parts.append(f'<div><span class="lbl">根拠</span>{self.evrefs(it.get("refs"))}</div>')
        if it.get("rationale"):
            parts.append(f'<div><span class="lbl">提案理由</span>{esc(it["rationale"])}</div>')
        used = self.used_in(iid)
        if used:
            parts.append(used)
        foot = '<footer class="card-foot">' + "".join(parts) + "</footer>" if parts else ""
        return (f'<article class="card {cls}{" retired" if st == "retired" else ""}" id="{esc(iid)}" data-basis="{esc(basis)}"{attrs}>'
                f'<header class="card-h"><div class="card-k"><span class="cid">{esc(iid)}</span>{esc(k)}</div>'
                f'<h3>{title}</h3><div class="card-b">{aside}{self.badge(basis)}{self.status_badge(st)}</div></header>'
                f'<div class="card-body">{body}</div>{foot}</article>')

    def used_in(self, i):
        """Backlinks grouped by kind, so a long list of IDs stays readable."""
        b = sorted(self.back.get(i, ()))
        if not b:
            return ""
        groups = defaultdict(list)
        for x in b:
            groups[KIND_LABEL.get(self.items[x][0], "")].append(x)
        parts = "".join(f'<span class="used-g"><span class="used-k">{esc(k)}</span>{self.refs(v, show_name=False)}</span>' for k, v in groups.items())
        return f'<div class="used"><span class="lbl">使用箇所</span>{parts}</div>'

    def dl(self, rows):
        rows = [(k, v) for k, v in rows if v not in (None, "", [])]
        return '<dl class="meta">' + "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>" if rows else ""

    def ul(self, items, cls=""):
        items = [i for i in items if i]
        return f'<ul class="{cls}">' + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else ""

    def lead(self, page):
        t = self.narr.get(page.replace(".html", ""))
        if not t:
            return ""
        self.note(f"narrative.pages.{page}", t)
        return f'<p class="lead">{self.autolink(t)}</p>'

    def words(self, vals, cls="word"):
        return "".join(f'<span class="{cls}">{esc(v)}</span>' for v in as_list(vals))

    # ================================================================ page frame
    def page(self, fname, body):
        title = dict(PAGES)[fname]
        group = GROUP_OF[fname]
        counts = self.nav_counts()
        nav = []
        for g, ps in NAV:
            nav.append(f'<p class="nav-g">{esc(g)}</p>')
            for f, t in ps:
                cur = ' aria-current="page"' if f == fname else ""
                n = counts.get(f)
                warn = " warn" if f == "issues.html" and self.n_blocking() else ""
                nb = f'<span class="nav-n{warn}">{n}</span>' if n is not None else ""
                nav.append(f'<a class="nav-a" href="{f}"{cur}><span>{esc(t)}</span>{nb}</a>')
        all_items = [it for k, it in self.items.values() if k not in ("source", "evidence", "question", "step")]
        side_basis = self.stack(self.basis_parts(all_items), legend=False)
        toc = ""
        if len(self.toc) > 1:
            toc = ('<nav class="toc" aria-label="このページの目次"><p class="toc-t">このページ</p><ol>'
                   + "".join(f'<li><a href="#{esc(a)}">{esc(t)}</a></li>' for a, t in self.toc) + "</ol></nav>")
        self.toc = []
        lead = self.lead(fname)
        return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="sumidashi build.py {VERSION}">
<title>{esc(title)}｜{esc(self.system)}</title>
<script>try{{var t=localStorage.getItem("bp-theme");if(t)document.documentElement.setAttribute("data-theme",t)}}catch(e){{}}</script>
<link rel="stylesheet" href="assets/site.css">
<link rel="stylesheet" href="assets/diagrams.css">
</head>
<body data-page="{esc(fname[:-5])}">
{D.DEFS}
<div class="app">
<aside class="side" id="side">
<a class="brand" href="index.html"><span class="brand-mark" aria-hidden="true">設</span><span class="brand-text"><span class="brand-name">{esc(self.system)}</span><span class="brand-sub">設計ドキュメント</span></span></a>
<nav class="nav" aria-label="ページ">{"".join(nav)}</nav>
<div class="side-foot"><p>根拠の内訳</p>{side_basis}<p class="build">ビルド {esc(self.date)}</p>{'<p class="build">共有用：引用と非公開資料の内容を伏せている</p>' if self.share else ''}</div>
</aside>
<div class="main">
<header class="top">
<button type="button" class="icon-btn menu-btn" aria-label="メニューを開く" aria-controls="side">☰</button>
<nav class="crumb" aria-label="現在地"><span>{esc(group)}</span><span class="crumb-sep">›</span><b>{esc(title)}</b></nav>
<button type="button" class="search-btn" id="open-search" aria-haspopup="dialog"><span>用語・ID・説明を検索</span><kbd>Ctrl K</kbd></button>
<div class="bfilter" role="group" aria-label="根拠の種類で絞り込む">
<button type="button" class="bf b-grounded" data-basis-toggle="grounded" aria-pressed="true">根拠あり</button>
<button type="button" class="bf b-inferred" data-basis-toggle="inferred" aria-pressed="true">推定</button>
<button type="button" class="bf b-proposed" data-basis-toggle="proposed" aria-pressed="true">提案</button>
</div>
<button type="button" class="icon-btn theme-btn" aria-label="表示テーマを切り替える" title="表示テーマ">◐</button>
</header>
<div class="content{' has-toc' if toc else ''}">
<main id="main">
<header class="page-head"><p class="eyebrow">{esc(group)}</p><h1>{esc(title)}</h1>{lead}</header>
{body}
</main>
{toc}
</div>
<footer class="foot">{esc(self.system)}　設計ドキュメント／ビルド {esc(self.date)}／sumidashi {VERSION}</footer>
</div>
</div>
<div class="palette" id="palette" role="dialog" aria-modal="true" aria-label="検索" hidden>
<div class="palette-box"><input type="search" id="q" placeholder="用語・ID・説明を検索（例：製造指図、F-003、げんぴん）" autocomplete="off" aria-label="検索語"><div id="results" role="listbox"></div>
<p class="palette-help"><kbd>↑</kbd><kbd>↓</kbd> 選択　<kbd>Enter</kbd> 移動　<kbd>Esc</kbd> 閉じる</p></div></div>
<div class="hovercard" id="hovercard" role="tooltip" hidden></div>
<script src="assets/data.js"></script>
<script src="assets/site.js"></script>
</body>
</html>
"""

    def n_blocking(self):
        return sum(1 for q in self.questions if q.get("status") == "open" and q.get("severity") == "blocking")

    def nav_counts(self):
        steps = [s for fl in self.flows for s in as_list(fl.get("steps"))]
        return {
            "actors.html": len(as_list(self.ov.get("actors"))) + len(as_list(self.ov.get("external_systems"))),
            "changes.html": sum(1 for s in steps if s.get("change") in ("new", "changed")) + sum(len(as_list(f.get("removed_steps"))) for f in self.flows),
            "glossary.html": len(self.gl), "data-model.html": len(self.ents), "domain-model.html": len(self.ctxs),
            "ontology.html": len(self.ots), "flows.html": len(self.flows), "functions.html": len(self.fns),
            "issues.html": sum(1 for q in self.questions if q.get("status") == "open"), "sources.html": len(self.sources),
        }

    def write(self, fname, body):
        if PAGE_STAGE.get(fname, 0) > self.stage:
            body = (f'<p class="notice">この資料はまだ作っていない。いまの設計は{esc(STAGE_NAME.get(self.stage, ""))}'
                    f'（ステージ{self.stage}）まで進んでいる。</p>') + body
        write_text(self.out / fname, self.page(fname, body))

    # ================================================================ model -> diagram input
    def lane_kind(self, ln):
        if ln == "SYS":
            return "system"
        return "external" if prefix_of(ln) == "XS" else "person"

    def swimlane(self, fl):
        lanes = [{"id": ln, "name": self.lanes_name.get(ln, ln), "kind": self.lane_kind(ln)} for ln in as_list(fl.get("lanes"))]
        steps = []
        for s in as_list(fl.get("steps")):
            nx = [(n.get("to"), n.get("when")) if isinstance(n, dict) else (n, None) for n in as_list(s.get("next"))]
            tip = [f'{s.get("id")} {s.get("action")}', s.get("description")]
            if s.get("function"):
                tip.append(f'機能: {s["function"]} {self.name_of(s["function"])}')
            steps.append({**s, "next": nx, "href": f'#{s.get("id")}', "lane_kind": self.lane_kind(s.get("lane")),
                          "tip": "\n".join(t for t in tip if t)})
        return D.svg_swimlane(lanes, steps, fl.get("start"), fl.get("trigger"), f'{fl.get("name")}の業務フロー', pool=f'{fl.get("id")} {fl.get("name")}')

    def er(self, ent_ids, title, compact=False, neighbours=True):
        s = set(ent_ids)
        rels = [r for r in self.rels if (r.get("from") in s or r.get("to") in s) and r.get("status") != "retired"]
        if not neighbours:
            rels = [r for r in rels if r.get("from") in s and r.get("to") in s]
        outside = []
        for r in rels:
            for e in (r.get("from"), r.get("to")):
                if e not in s and e not in outside:
                    outside.append(e)
        ents = {e.get("id"): e for e in self.ents}
        nodes = []
        for eid in list(ent_ids) + outside:
            e = ents.get(eid)
            if not e:
                continue
            ctx = self.items.get(self.ent_ctx.get(eid), ("", {}))[1].get("name", "未割当")
            nodes.append({"id": eid, "name": e.get("name"), "kind": e.get("kind"), "description": e.get("description"),
                          "attrs": [(a.get("name"), a.get("key")) for a in as_list(e.get("attributes")) if isinstance(a, dict)],
                          "href": f"data-model.html#{eid}", "outside": eid in outside, "note": f"{ctx}のエンティティ"})
        return D.svg_er(nodes, rels, title, compact=compact)

    def er_overview(self):
        ents = [e for e in self.ents if e.get("id")]
        known = {e["id"] for e in ents}
        groups = [{"id": c.get("id"), "name": c.get("name"), "kicker": f'{L["class"].get(c.get("classification"), "")}・{c.get("id")}',
                   "cls": f'cls-{c.get("classification")}', "href": f'#ctx-{c.get("id")}',
                   "members": [e for e in as_list(c.get("entities")) if e in known]} for c in self.ctxs]
        rest = [e["id"] for e in ents if e["id"] not in self.ent_ctx]
        if rest:
            groups.append({"id": "other", "name": "コンテキスト未割当", "kicker": "", "cls": "", "href": "#ctx-other", "members": rest})
        nodes = [{"id": e["id"], "name": e.get("name"), "kind": e.get("kind"), "description": e.get("description"),
                  "href": f'data-model.html#{e["id"]}'} for e in ents]
        rels = [r for r in self.rels if r.get("status") != "retired"]
        return D.svg_er_overview(groups, nodes, rels, "概念データモデルの全体図")

    # ================================================================ pages
    def p_index(self):
        ov, B = self.ov, []
        problems, goals = as_list(ov.get("problems")), as_list(ov.get("goals"))
        steps = [s for fl in self.flows for s in as_list(fl.get("steps"))]
        openq = [q for q in self.questions if q.get("status") == "open"]
        blocking = [q for q in openq if q.get("severity") == "blocking"]
        # blocking items assumed to keep going (gate passed without the user) still need confirmation
        assumed_b = [q for q in self.questions if q.get("status") == "assumed" and q.get("severity") == "blocking"]
        asks = self.ul([f'{self.ref(q["id"], False)}<span class="hero-ask">{esc(q.get("ask"))}</span>' for q in blocking], "hero-asks")
        side = '<p class="hero-k">いま決めてほしいこと</p>' + asks if asks else ""
        if assumed_b:
            side += (f'<p class="hero-k{" hero-k2" if asks else ""}">仮定で進めた判断（確かめてほしい）</p>'
                     + self.ul([f'{self.ref(q["id"], False)}<span class="hero-ask">{esc(q.get("topic") or q.get("ask"))}</span>'
                                for q in assumed_b], "hero-asks"))
        rereview = as_list((self.report.get("evidence_changes") or {}).get("rereview"))
        if rereview:
            side += (f'<p class="hero-k{" hero-k2" if side else ""}">承認後に根拠や内容が変わった項目（見直してほしい）</p>'
                     f'<p>{self.refs(rereview, False)}</p>')
        side = side or '<p class="hero-k">いま決めてほしいこと</p><p class="none">要回答の事項はない。</p>'
        B.append(f'<div class="hero"><div class="hero-main"><p class="hero-k">目的</p>'
                 f'<p class="hero-purpose">{self.autolink(self.note("overview.purpose", ov.get("purpose")))}</p>'
                 f'<p class="hero-bg">{self.autolink(self.note("overview.background", ov.get("background")))}</p></div>'
                 f'<div class="hero-side">'
                 + side
                 + '<a class="more" href="issues.html">未決事項をすべて見る</a></div></div>')
        B.append(self.kpis([
            (len(goals), "目標", f"課題 {len(problems)}件から", "#goals"),
            (len(self.flows), "業務フロー", f"手順 {len(steps)}", "flows.html"),
            (len(self.fns), "機能", f"必須 {sum(1 for f in self.fns if f.get('priority') == 'must')}", "functions.html"),
            (len(self.ents), "エンティティ", f"関連 {len(self.rels)}", "data-model.html"),
            (len(self.gl), "用語", f"別名 {sum(len(as_list(t.get('aliases'))) for t in self.gl)}", "glossary.html"),
            (len(openq), "未決事項", f"要回答 {len(blocking)}" + (f"・仮定 {len(assumed_b)}" if assumed_b else ""),
             "issues.html", "warn" if blocking or assumed_b else ""),
        ]))
        gcards = []
        for g in goals:
            self.note(f"{g.get('id')}.statement", g.get("statement"))
            fls = [f.get("id") for f in self.flows if g.get("id") in as_list(f.get("goals"))]
            probs = "".join(f'<li>{self.ref(p, False)}{esc(self.name_of(p))}</li>' for p in as_list(g.get("problems")))
            body = (f'<p class="goal-ind"><span class="lbl">指標</span>{esc(g.get("indicator") or "未設定")}</p>'
                    + (f'<div class="goal-from"><span class="lbl">解決する課題</span><ul class="plain">{probs}</ul></div>' if probs else "")
                    + f'<div><span class="lbl">担う業務フロー</span>{self.refs(fls, empty="まだない")}</div>')
            gcards.append(self.card(g, esc(g.get("statement")), body, "goal"))
        orphan_pr = [p for p in problems if not any(p.get("id") in as_list(g.get("problems")) for g in goals)]
        extra = ('<p class="warnline">どの目標にも結びついていない課題：' + "".join(self.ref(p["id"]) for p in orphan_pr) + "</p>") if orphan_pr else ""
        pcards = "".join(self.card(p, esc(p.get("statement")), "", "problem") for p in problems)
        B.append(self.section("goals", "課題と目標", f'<div class="pg"><div><h3 class="col-h">課題</h3>{pcards}</div>'
                              f'<div class="pg-arrow" aria-hidden="true">→</div><div><h3 class="col-h">目標</h3>{"".join(gcards)}</div></div>{extra}'))
        sc = ov.get("scope") or {}
        B.append(self.section("scope", "範囲",
                              '<div class="scope"><div class="scope-in"><h3>対象</h3>' + self.ul([esc(x) for x in as_list(sc.get("in"))])
                              + '</div><div class="scope-out"><h3>対象外</h3>' + self.ul([esc(x) for x in as_list(sc.get("out"))]) + "</div></div>"))
        actors, xss = as_list(ov.get("actors")), as_list(ov.get("external_systems"))
        svg = D.svg_context(self.system, [{"id": a["id"], "name": a.get("name"), "role": a.get("role"), "href": f'actors.html#{a["id"]}'} for a in actors],
                            [{**x, "href": f'actors.html#{x["id"]}'} for x in xss], "システムの位置づけ")
        B.append(self.section("context", "システムの位置づけ", self.figure(
            svg, "人と外部システムがこのシステムとどう関わるか。箱を選ぶと利用者別ビューに移る。",
            self.legend([("sw-actor", "人・組織"), ("sw-system", "このシステム"), ("sw-xs", "外部システム")]))))
        rows = []
        for fl in self.flows:
            c = Counter(s.get("change") for s in as_list(fl.get("steps")))
            rows.append(f'<div class="chg-row"><a href="flows.html#{esc(fl["id"])}" data-id="{esc(fl["id"])}">{esc(fl.get("name"))}</a>'
                        + self.stack([(c["new"], "c-new", "新規"), (c["changed"], "c-changed", "変更"), (c["kept"], "c-kept", "継続"),
                                      (len(as_list(fl.get("removed_steps"))), "c-removed", "廃止")]) + "</div>")
        B.append(self.section("changes", "業務がどう変わるか", '<div class="chg-rows">' + "".join(rows) + '</div><a class="more" href="changes.html">変わることを詳しく見る</a>'))
        cols = []
        for key, title in (("principles", "設計方針"), ("constraints", "制約"), ("nfr_highlights", "非機能要件の要点")):
            vals = [self.note(f"overview.{key}", v) for v in as_list(ov.get(key))]
            cols.append(f'<div class="panel"><h3>{title}</h3>' + (self.ul([self.autolink(v) for v in vals]) or '<p class="none">なし</p>') + "</div>")
        B.append(self.section("principles", "方針と制約", '<div class="panels3">' + "".join(cols) + "</div>"))
        rows = []
        for name, items, page in (("用語", self.gl, "glossary.html"), ("エンティティ", self.ents, "data-model.html"), ("業務フロー", self.flows, "flows.html"),
                                  ("機能", self.fns, "functions.html"), ("オブジェクト型", self.ots, "ontology.html")):
            n = len(items)
            rev = sum(1 for i in items if i.get("status") == "reviewed")
            rows.append([f'<a href="{page}">{esc(name)}</a>', str(n), self.stack(self.basis_parts(items), legend=False),
                         f'<span class="prog"><span style="width:{pct(rev, n)}%"></span></span> {rev}/{n}'])
        B.append(self.section("status", "検討の状況", self.table(["成果物", "件数", "根拠の内訳", "レビュー済"], rows, "status-t", sortable=False)
                              + '<p class="legend-line">' + self.legend([("b-grounded", "根拠あり"), ("b-inferred", "推定"), ("b-proposed", "提案")]) + "</p>"))
        self.write("index.html", "".join(B))

    def p_actors(self):
        ov, B = self.ov, []
        everyone = [(a, "actor") for a in as_list(ov.get("actors"))] + [(x, "xs") for x in as_list(ov.get("external_systems"))]
        B.append('<div class="who">' + "".join(
            f'<a class="who-c {k}" href="#{esc(a["id"])}"><span class="who-k">{"外部システム" if k == "xs" else L["akind"].get(a.get("kind"), "人")}</span>'
            f'<b>{esc(a.get("name"))}</b><span class="muted small">{len(self.lane_steps.get(a["id"], []))}手順</span></a>' for a, k in everyone) + "</div>")
        for a, k in everyone:
            aid = a["id"]
            mine = self.lane_steps.get(aid, [])
            by_flow = defaultdict(list)
            for fl, s in mine:
                by_flow[fl["id"]].append(s)
            blocks = []
            for fid, ss in by_flow.items():
                fl = self.items[fid][1]
                lis = "".join(
                    f'<li class="chg-{esc(s.get("change"))}"><a class="step-a" href="flows.html#{esc(s["id"])}" data-id="{esc(s["id"])}">{esc(s.get("action"))}</a>'
                    f'<span class="step-tags">{self.tag("steptype", s.get("type")) if s.get("type") == "decision" else ""}{self.tag("via", s.get("via"))}{self.tag("change", s.get("change"))}</span>'
                    + (f'<span class="step-fn">{self.ref(s["function"])}</span>' if s.get("function") else "") + "</li>" for s in ss)
                blocks.append(f'<div class="af"><h4><a href="flows.html#{esc(fid)}" data-id="{esc(fid)}">{esc(fl.get("name"))}</a></h4><ol class="steps">{lis}</ol></div>')
            fns = sorted({s.get("function") for _, s in mine if s.get("function")} | {f["id"] for f in self.fns if aid in as_list(f.get("actors"))})
            decisions = [s for _, s in mine if s.get("type") == "decision"]
            body = ""
            if k == "actor":
                body += f'<p class="def">{self.autolink(self.note(aid + ".role", a.get("role")))}</p>'
            else:
                body += self.dl([("やり取りする情報", esc(a.get("exchanges"))), ("方向", self.tag("direction", a.get("direction")))])
            body += self.kpis([(len(by_flow), "業務フロー", "", None), (len(mine), "担当する手順", "", None), (len(fns), "使う機能", "", None),
                               (len(decisions), "判断する場面", "", None)])
            dec = ""
            if decisions:
                dec = '<h4 class="sub-h">判断する場面</h4>' + self.ul([f'{self.ref(s["id"], False)}{esc(s.get("action"))}：'
                                                                 + "／".join(esc(n.get("when")) for n in as_list(s.get("next")) if isinstance(n, dict)) for s in decisions], "plain")
            body += ('<div class="cols2"><div><h4 class="sub-h">担当する手順（業務フロー順）</h4>' + ("".join(blocks) or '<p class="none">業務フローに登場しない</p>')
                     + f'</div><div><h4 class="sub-h">使う機能</h4>{self.refs(fns, empty="なし")}{dec}</div></div>')
            B.append(self.card(a, esc(a.get("name")), body, "actor-card", kicker="外部システム" if k == "xs" else L["akind"].get(a.get("kind"), "")))
        self.write("actors.html", "".join(B))

    def p_changes(self):
        B = []
        steps = [s for fl in self.flows for s in as_list(fl.get("steps"))]
        c = Counter(s.get("change") for s in steps)
        removed = sum(len(as_list(f.get("removed_steps"))) for f in self.flows)
        B.append(self.kpis([(c["new"], "新規の手順", "これまでなかった", "#flows-new", "t-new"), (c["changed"], "変更する手順", "やり方が変わる", "#flows-new", "t-changed"),
                            (c["kept"], "継続する手順", "今と同じ", None), (removed, "廃止する手順", "なくなる", "#flows-new", "t-removed")]))
        sections = []
        for fl in self.flows:
            rows = []
            for s in as_list(fl.get("steps")):
                if s.get("change") not in ("new", "changed"):
                    continue
                asis = self.ev_quotes(s.get("as_is_refs")) or ('<span class="none">―</span>' if s.get("change") == "new" else '<span class="warnline">現行の根拠が未記入</span>')
                rows.append(([self.tag("change", s.get("change")),
                              f'<a class="step-a" href="flows.html#{esc(s["id"])}" data-id="{esc(s["id"])}">{esc(s.get("action"))}</a>'
                              + (f'<p class="muted small">{esc(s.get("description"))}</p>' if s.get("description") else ""),
                              esc(self.lanes_name.get(s.get("lane"), s.get("lane"))),
                              self.ev_quotes(s.get("resolves")) or '<span class="none">未記入</span>', asis], f'class="chg-{esc(s.get("change"))}"'))
            for r in as_list(fl.get("removed_steps")):
                rows.append(([self.tag("change", "removed"), f'<s>{esc(r.get("action"))}</s><p class="muted small">{esc(r.get("reason"))}</p>', "―", "―",
                              self.ev_quotes(r.get("as_is_refs"))], 'class="chg-removed"'))
            kept = [s for s in as_list(fl.get("steps")) if s.get("change") == "kept"]
            inner = self.table(["変化", "手順", "担当", "解決する課題（根拠）", "現行のやり方（根拠）"], rows, "changes", sortable=False) if rows else '<p class="none">変化はない。</p>'
            if fl.get("change_summary"):
                inner = f'<p>{esc(fl["change_summary"])}</p>' + inner
            if kept:
                inner += f'<details class="kept"><summary>継続する手順（{len(kept)}）</summary>' + self.ul([self.ref(s["id"]) for s in kept]) + "</details>"
            sections.append(f'<div class="flow-chg"><h3>{self.ref(fl["id"])}</h3>{inner}</div>')
        B.append(self.section("flows-new", "業務フローの手順の変化", "".join(sections)))
        rows = []
        for ch in ("new", "changed"):
            for f in self.fns:
                if f.get("change") == ch:
                    rows.append([self.tag("change", ch), self.ref(f["id"]), self.autolink(f.get("summary")), self.tag("ftype", f.get("type"))])
        B.append(self.section("functions", "新しく作る機能と変わる機能", self.table(["変化", "機能", "概要", "種別"], rows, sortable=False) if rows else '<p class="none">なし</p>'))
        self.write("changes.html", "".join(B))

    def p_glossary(self):
        def row_of(reading):
            ch = (reading or "?")[0]
            return next((h for h, chars in GOJUON if ch in chars), "他")

        groups = defaultdict(list)
        for t in sorted(self.gl, key=lambda t: (t.get("reading") or "", t.get("id"))):
            groups[row_of(t.get("reading"))].append(t)
        order = [h for h, _ in GOJUON] + ["他"]
        ctx_btn = "".join(f'<button type="button" class="chipbtn" data-ctx="{esc(c["id"])}" aria-pressed="false">{esc(c.get("name"))}</button>' for c in self.ctxs)
        B = ['<div class="toolbar sticky-tools"><nav class="kana" aria-label="五十音索引">' + "".join(
            f'<a href="#kana-{h}">{h}</a>' if groups.get(h) else f'<span>{h}</span>' for h in order) + "</nav>"
             '<input type="search" class="filter" data-filter-target="#terms" placeholder="用語を絞り込む" aria-label="用語を絞り込む">'
             + (f'<div class="ctxfilter" data-filter-target="#terms" role="group" aria-label="コンテキストで絞り込む">{ctx_btn}</div>' if ctx_btn else "")
             + '</div><div id="terms">']
        used_by_term = defaultdict(set)
        for e in self.ents:
            used_by_term[e.get("term")].add(e["id"])
        for c in self.ctxs:
            for t in as_list(c.get("terms")):
                used_by_term[t].add(c["id"])
        for h in order:
            if not groups.get(h):
                continue
            cards = []
            for t in groups[h]:
                tid = t["id"]
                term = t.get("term") or ""
                flows_using = [f["id"] for f in self.flows if term and any(term in (s.get("action") or "") + (s.get("description") or "") for s in as_list(f.get("steps")))]
                self.note(f"{tid}.definition", t.get("definition"))
                name = f'<dfn>{esc(term)}</dfn>' + (f'<span class="qual">（{esc(t["qualifier"])}）</span>' if t.get("qualifier") else "")
                body = (f'<p class="reading">{esc(t.get("reading"))}' + (f'<span class="en">{esc(t.get("en"))}</span>' if t.get("en") else "") + "</p>"
                        f'<p class="def">{self.autolink(t.get("definition"), None, t.get("context"), tid)}</p>'
                        + self.dl([("別名", self.words(t.get("aliases"))), ("使わない語", self.words(t.get("avoid"), "word avoid")),
                                   ("コンテキスト", self.ref(t["context"]) if t.get("context") else ""),
                                   ("関連する用語", self.refs(t.get("related")) if t.get("related") else ""),
                                   ("表すもの", self.refs(sorted(used_by_term.get(tid, ()))) if used_by_term.get(tid) else ""),
                                   ("登場する業務フロー", self.refs(flows_using) if flows_using else "")]))
                ctxs = {self.ent_ctx.get(e) for e in used_by_term.get(tid, ()) if prefix_of(e) == "E"}
                ctxs |= {x for x in used_by_term.get(tid, ()) if prefix_of(x) == "BC"}
                if t.get("context"):
                    ctxs.add(t["context"])
                attr = f' data-ctx="{esc(" ".join(sorted(x for x in ctxs if x)))}"'
                cards.append(self.card(t, name, body, "term-card", attrs=attr))
            B.append(f'<section class="kana-sec" id="kana-{h}"><h2 class="kana-h">{h}</h2><div class="grid2">{"".join(cards)}</div></section>')
        B.append("</div>")
        self.write("glossary.html", "".join(B))

    def p_data_model(self):
        B = []
        legend = (self.legend([("sw-res", "リソース（継続して存在するもの）"), ("sw-evt", "イベント（ある時点で起きたことの記録）"), ("sw-out", "他のコンテキストのもの")])
                  + '<span class="dg-legend-svg">' + D.svg_er_legend() + "</span>")
        alt = self.table(["ID", "主体", "関係", "相手", "多重度", "主体側／相手側"], self.rel_rows(self.rels))
        if self.ctxs:
            overview = self.figure(self.er_overview(), "色の付いた領域がコンテキストで、上流のコンテキストから順に並べた。領域の中では上の箱ほど基準になるもの。"
                                   "コンテキストをまたぐ関連も線で結び、領域の間を通した。箱を選ぶと詳細に移り、箱や線に重ねると関連する線が強調される。", legend, alt)
        else:
            overview = self.figure(self.er([e["id"] for e in self.ents], "概念データモデルの全体図", compact=True, neighbours=False),
                                   "すべてのエンティティと関連。箱を選ぶと詳細に移る。上の箱ほど基準になるもの、下ほどそれを参照する記録。", legend, alt)
        B.append(self.section("overview", "全体図", overview))
        groups = [(c.get("id"), c.get("name"), as_list(c.get("entities"))) for c in self.ctxs]
        rest = [e.get("id") for e in self.ents if e.get("id") not in self.ent_ctx]
        if rest:
            groups.append(("other", "コンテキスト未割当", rest))
        ents = {e.get("id"): e for e in self.ents}
        for cid, cname, eids in groups:
            inner = ""
            if len(eids) <= 25:
                inner += self.figure(self.er(eids, f"{cname}のエンティティ"), f"{cname}のエンティティと属性。点線の箱は他のコンテキストのエンティティ。", legend)
            else:
                inner += '<p class="notice">エンティティが25を超えるため、図は全体図だけで示す。</p>'
            inner += "".join(self.entity_card(ents[eid], cid) for eid in eids if eid in ents)
            ctx_it = self.items.get(cid, ("", {}))[1]
            B.append(self.section(f"ctx-{cid}", cname, inner, self.autolink(ctx_it.get("responsibility")) if ctx_it else None))
        B.append(self.section("relationships", "関連一覧", self.table(["ID", "主体", "関係", "相手", "多重度", "主体側／相手側"], self.rel_rows(self.rels, anchor=True))))
        self.write("data-model.html", "".join(B))

    def rel_sentence(self, r):
        card = r.get("cardinality", "")
        left, right = card.split(":") if ":" in card else ("", "")
        many = {"N": "複数の", "M": "複数の", "1": "1つの"}
        opt = r.get("optional") or {}
        f, t = self.name_of(r.get("from")), self.name_of(r.get("to"))
        s = f'{esc(f)}は{many.get(right, "")}{esc(t)}を{esc(r.get("verb"))}'
        n1 = f'{esc(f)}から見て{esc(t)}は' + ("なくてもよい" if opt.get("from") else "必ずある")
        n2 = f'{esc(t)}から見て{esc(f)}は' + ("なくてもよい" if opt.get("to") else "必ずある") + (f'（{many.get(left, "")}{esc(f)}）' if left else "")
        return f'<li>{self.ref(r["id"], False)}<b>{s}</b><span class="muted small">{n1}。{n2}。</span></li>'

    def entity_card(self, e, cid):
        eid = e["id"]
        linked = set()
        attrs = [a for a in as_list(e.get("attributes")) if isinstance(a, dict)]
        rows = []
        for a in attrs:
            self.note(f"{eid}.attr", a.get("description"))
            nm = esc(a.get("name"))
            nm = f'<b class="key" title="識別する属性">◆ {nm}</b>' if a.get("key") else nm
            vals = self.words(a.get("values")) + (f'<span class="muted">例：{esc(a.get("example"))}</span>' if a.get("example") else "")
            rows.append([nm, self.autolink(a.get("description"), linked, cid), vals])
        at = self.table(["属性", "説明", "区分値・例"], rows, "attrs", sortable=False)
        states = ""
        if e.get("states"):
            # only the transitions the model states: guessing them from the order of the states
            # would draw changes nobody decided (完了 → 取消) and hide the real final states
            trs = []
            for t in as_list(e.get("transitions")):
                if not isinstance(t, dict):
                    continue
                by = t.get("by")
                trs.append({"from": t.get("from"), "to": t.get("to"), "label": self.name_of(by) if prefix_of(by) else by})
            if trs:
                sts, term = as_list(e["states"]), as_list(e.get("terminal"))
                leaving = {t["from"] for t in trs if t.get("from") is not None and t.get("to") != t["from"]}
                dead = [s for s in sts if s not in leaving and s not in term]
                states = '<h4 class="sub-h">状態の移り変わり</h4>' + self.figure(
                    D.svg_states(sts, trs, f'{e.get("name")}の状態遷移', term),
                    "矢印のラベルは状態を変える機能や出来事。二重枠はそれ以上変わらない状態（終端）。破線の枠は、次の状態が定義されていない状態。")
                if dead:
                    states += f'<p class="notice">遷移が未定義: {esc("、".join(map(str, dead)))}</p>'
            else:
                states = ('<h4 class="sub-h">状態</h4><p>' + self.words(e["states"]) + '</p>'
                          '<p class="notice">どの状態からどの状態へ移るか（状態遷移）は、まだ定義されていない。</p>')
        rules = [r for r in self.rules if r.get("entity") == eid]
        if rules:
            states += '<h4 class="sub-h">業務ルール</h4><ul class="plain">' + "".join(
                f'<li>{self.rule_ref(r["id"])}' + (f'<span class="muted small">禁じる遷移：{self.forbids_html(r, "、")}</span>' if r.get("forbids") else "")
                + "</li>" for r in rules) + "</ul>"
        rels = [r for r in self.rels if eid in (r.get("from"), r.get("to"))]
        crud = {f["id"]: (f.get("entities") or {}).get(eid) for f in self.fns if (f.get("entities") or {}).get(eid)}
        use = ""
        if crud:
            use += '<h4 class="sub-h">機能からの読み書き</h4><ul class="crud-list">' + "".join(f"<li>{self.crud(v)}{self.ref(fid)}</li>" for fid, v in crud.items()) + "</ul>"
        rd, wr = self.ent_read.get(eid, []), self.ent_write.get(eid, [])
        if rd or wr:
            use += '<h4 class="sub-h">業務フローでの扱い</h4>' + self.dl([("参照する手順", self.refs([s["id"] for s in rd], empty="なし")),
                                                                    ("更新する手順", self.refs([s["id"] for s in wr], empty="なし"))])
        ot = self.ot_of.get(eid)
        body = (f'<p class="def">{self.autolink(self.note(eid + ".description", e.get("description")), linked, cid, e.get("term"))}</p>'
                + self.dl([("用語", self.ref(e.get("term"))), ("発生日時", esc(e.get("occurs_at"))),
                           ("規模", esc(e.get("volume"))), ("オブジェクト型", self.ref(ot["id"]) if ot else "")])
                + '<h4 class="sub-h">属性</h4>' + at + '<div class="cols2"><div>'
                + ('<h4 class="sub-h">関連</h4><ul class="rel-list">' + "".join(self.rel_sentence(r) for r in rels) + "</ul>" if rels else "")
                + "</div><div>" + use + "</div></div>" + states)
        return self.card(e, esc(e.get("name")), body, f"entity k-{esc(e.get('kind'))}", self.tag("ekind", e.get("kind")))

    def rel_rows(self, rels, anchor=False):
        rows = []
        for r in rels:
            opt = r.get("optional") or {}
            first = f'<span id="{esc(r.get("id"))}" class="cid">{esc(r.get("id"))}</span>' if anchor else self.ref(r.get("id"), False)
            rows.append(([first, self.ref(r.get("from")), esc(r.get("verb")), self.ref(r.get("to")), esc(r.get("cardinality")),
                          ("任意" if opt.get("from") else "必須") + "／" + ("任意" if opt.get("to") else "必須")], f'data-basis="{esc(r.get("basis"))}"'))
        return rows

    def p_domain(self):
        B = []
        nodes, edges = [], []
        for c in self.ctxs:
            n_ent = len(as_list(c.get("entities")))
            n_agg = sum(1 for a in self.aggs if a.get("context") == c.get("id"))
            nodes.append({"id": c["id"], "kicker": f'{L["class"].get(c.get("classification"), "")}・{c["id"]}', "title": D.wrap(c.get("name"), 160, 13.5, 2),
                          "sub": [f"エンティティ {n_ent}・集約 {n_agg}"], "band": True, "cls": f'cls-{c.get("classification")}', "href": f'#{c["id"]}'})
        for m in self.cmap:
            rel = L["relation"].get(m.get("relation"), m.get("relation"))
            edges.append({"id": m["id"], "src": m["from"], "dst": m["to"], "label": rel, "tip": f'{m["id"]} {rel}：{m.get("crossing")}'})
        alt = self.table(["ID", "上流（供給側）", "下流（利用側）", "関係", "境界を越えるもの"],
                         [[f'<span id="{esc(m["id"])}" class="cid">{esc(m["id"])}</span>', self.ref(m.get("from")), self.ref(m.get("to")),
                           esc(L["relation"].get(m.get("relation"), m.get("relation"))), esc(m.get("crossing"))] for m in self.cmap], sortable=False)
        B.append(self.section("context-map", "コンテキストマップ", self.figure(
            D.svg_graph(nodes, edges, "コンテキストマップ", "LR", "dg-cmap", node_sep=40, rank_sep=50, inline_labels=True, fold=True),
            "矢印は上流（供給側）から下流（利用側）へ。ラベルは関係の種類で、境界を越えるものは矢印に重ねると出る（表でも見られる）。",
            self.legend([("sw-core", "コア"), ("sw-sup", "支援"), ("sw-gen", "汎用")])) + '<details class="alt" open><summary>表で見る</summary>' + alt + "</details>"))
        cards = []
        for c in self.ctxs:
            cid = c["id"]
            aggs = [a["id"] for a in self.aggs if a.get("context") == cid]
            evs = [e["id"] for e in self.events if self.event_ctx(e) == cid]
            body = (f'<p class="def">{self.autolink(self.note(cid + ".responsibility", c.get("responsibility")), None, cid)}</p>'
                    + self.dl([("分類", self.tag("class", c.get("classification"))), ("エンティティ", self.refs(c.get("entities"))), ("集約", self.refs(aggs, empty="なし")),
                               ("発生させるイベント", self.refs(evs, empty="なし")), ("主な用語", self.refs(c.get("terms"), empty="なし"))]))
            cards.append(self.card(c, esc(c.get("name")), body, f'ctx cls-{esc(c.get("classification"))}'))
        B.append(self.section("contexts", "境界づけられたコンテキスト", '<div class="grid2">' + "".join(cards) + "</div>"))
        B.append(self.section("event-flow", "イベントの流れ", self.figure(
            self.event_flow(), "機能やシステムが出来事（ドメインイベント）を起こし、ポリシーが次の機能や業務フローを動かす。",
            self.legend([("sw-cmd", "機能・操作"), ("sw-ev", "ドメインイベント"), ("sw-pol", "ポリシー"), ("sw-agg", "集約"), ("sw-ext", "外部システム"), ("sw-flow", "業務フロー")]))))
        cards = []
        for a in self.aggs:
            inv = "".join(self.invariant_html(a, i) for i in as_list(a.get("invariants")) if isinstance(i, dict))
            body = ((f'<p class="notice">境界はレビュー待ち。下の不変条件を守るため、このまとまりを一度に更新する。</p>' if a.get("review") == "required" else "")
                    + self.dl([("コンテキスト", self.ref(a.get("context"))), ("ルート", self.ref(a.get("root"))), ("メンバー", self.refs(a.get("members"), empty="ルートのみ"))])
                    + f'<h4 class="sub-h">不変条件（常に守るルール）</h4><ol class="inv">{inv}</ol>')
            aside = '<span class="badge review">境界レビュー待ち</span>' if a.get("review") == "required" else ""
            cards.append(self.card(a, esc(a.get("name")), body, "agg", aside))
        B.append(self.section("aggregates", "集約", '<div class="grid2">' + "".join(cards) + "</div>"))
        if self.rules:
            cards = []
            for r in self.rules:
                self.note(r["id"] + ".statement", r.get("statement"))
                body = self.dl([("エンティティ", self.ref(r["entity"]) if r.get("entity") else ""),
                                ("禁じる状態遷移", self.forbids_html(r)), ("コンテキスト", self.ref(r["context"]) if r.get("context") else "")])
                cards.append(self.card(r, esc(r.get("statement")), body, "rule"))
            B.append(self.section("rules", "業務ルール", '<div class="grid2">' + "".join(cards) + "</div>",
                                  "集約の不変条件、業務フローの分岐、機能のルール、アクション型の事前条件が、同じ判断をこのIDで参照する。"
                                  "各カードの使用箇所が、そのルールを適用している所。"))
        rows = []
        for e in self.events:
            self.note(e["id"] + ".name", e.get("name"))
            rows.append(([f'<span id="{esc(e["id"])}" class="cid">{esc(e["id"])}</span>', f'<b>{esc(e.get("name"))}</b>', self.ref(e.get("raised_by")),
                          self.words(e.get("payload")), self.refs(self.event_consumers(e)), self.badge(e.get("basis"))], f'data-basis="{esc(e.get("basis"))}"'))
        B.append(self.section("events", "ドメインイベント", self.table(["ID", "イベント", "発生元", "伝える内容", "受け手", "根拠"], rows)))
        cards = []
        for p in self.policies:
            self.note(p["id"] + ".then", p.get("then"))
            body = (f'<div class="when-then"><div class="wt-when"><span class="lbl">このとき</span>{self.ref(p.get("when"))}</div><div class="wt-arrow" aria-hidden="true">→</div>'
                    f'<div class="wt-then"><span class="lbl">こうする</span><p>{self.autolink(p.get("then"))}</p>{self.ref(p["action"]) if p.get("action") else ""}</div></div>')
            cards.append(self.card(p, esc(p.get("name")), body, "policy"))
        B.append(self.section("policies", "ポリシー（〜されたら〜する）", '<div class="grid2">' + "".join(cards) + "</div>"))
        self.write("domain-model.html", "".join(B))

    def invariant_html(self, a, i):
        """An invariant: its own statement, or the business rule it names."""
        text = self.autolink(self.note(a["id"] + ".inv", i.get("statement")), None, a.get("context")) if i.get("statement") else ""
        if i.get("rule"):
            text = f'{self.ref(i["rule"], False)} {text}' if text else self.rule_ref(i["rule"])
        return f'<li>{text}{self.evrefs(i.get("refs"))}</li>'

    # a business rule has one card (domain-model.html); everywhere else its ID links there, shown with its statement
    def rule_ref(self, rid):
        """The rule's ID chip and its statement as text: a chip does not wrap, and statements are long."""
        rid = rid.strip()
        return f'{self.ref(rid, False)} <span>{self.autolink(self.items.get(rid, ("", {}))[1].get("statement"))}</span>'

    def is_rule(self, v):
        return isinstance(v, str) and self.items.get(v.strip(), ("",))[0] == "rule"

    def rule_or_text(self, v, link_terms=True):
        """An entry of a function's rules or an action type's preconditions: a rule ID or a sentence."""
        if self.is_rule(v):
            return self.rule_ref(v)
        return self.autolink(v) if link_terms else esc(v)

    def rule_plain(self, v):
        """The same in plain text (CSV, diagram tooltips): 「BR-001 着手済みの製造指図は取り消せない。」."""
        return f'{v.strip()} {self.items[v.strip()][1].get("statement")}' if self.is_rule(v) else str(v)

    def forbids_html(self, r, sep="<br>"):
        return sep.join(f'{esc("・".join(map(str, as_list(fb.get("from")))))} → {esc(fb.get("to"))}'
                        for fb in as_list(r.get("forbids")) if isinstance(fb, dict))

    def event_consumers(self, e):
        """Policies derived from `when` first, then the other written consumers (BC, XS): the table agrees with the wiring."""
        derived = [p["id"] for p in self.policies if p.get("when") == e["id"]]
        return derived + [c for c in as_list(e.get("consumers")) if c not in derived]

    def event_ctx(self, e):
        rb = e.get("raised_by")
        p = prefix_of(rb)
        if p in ("AG", "F"):
            return self.items.get(rb, ("", {}))[1].get("context")
        if p == "STEP":
            s = self.items.get(rb, ("", {}))[1]
            if s.get("function"):
                return self.items.get(s["function"], ("", {}))[1].get("context")
        return None

    def event_flow(self):
        nodes, edges, seen_n, seen_e = [], [], set(), set()

        def node(nid, cls, kicker, title, href):
            if nid in seen_n:
                return
            seen_n.add(nid)
            nodes.append({"id": nid, "cls": cls, "kicker": kicker, "title": D.wrap(title, 140, 13.5, 3), "href": href, "data_id": nid})

        def edge(a, b):
            if (a, b) in seen_e or a == b:
                return
            seen_e.add((a, b))
            edges.append({"id": f"{a}>{b}", "src": a, "dst": b})

        def cmd(fid):
            node(fid, "n-cmd", fid, self.name_of(fid), self.href(fid))

        for e in self.events:
            node(e["id"], "n-event", e["id"], e.get("name"), f'#{e["id"]}')
            rb = e.get("raised_by")
            p = prefix_of(rb)
            if p == "AG":
                node(rb, "n-agg", "集約", self.name_of(rb), f"#{rb}")
                edge(rb, e["id"])
            elif p == "F":
                cmd(rb)
                edge(rb, e["id"])
            elif p == "STEP":
                s = self.items.get(rb, ("", {}))[1]
                if s.get("function"):
                    cmd(s["function"])
                    edge(s["function"], e["id"])
                elif prefix_of(s.get("lane")) == "XS":
                    node(s["lane"], "n-ext", "外部システム", self.name_of(s["lane"]), self.href(s["lane"]))
                    edge(s["lane"], e["id"])
        for fl in self.flows:
            for s in as_list(fl.get("steps")):
                if s.get("event") in seen_n and s.get("function"):
                    cmd(s["function"])
                    edge(s["function"], s["event"])
            if fl.get("trigger_event") in seen_n:
                node(fl["id"], "n-flow", "業務フロー", fl.get("name"), f'flows.html#{fl["id"]}')
                edge(fl["trigger_event"], fl["id"])
        for a in self.ats:
            for eff in as_list(a.get("effects")):
                if isinstance(eff, dict) and eff.get("raise") in seen_n and a.get("function"):
                    cmd(a["function"])
                    edge(a["function"], eff["raise"])
        for p in self.policies:
            if p.get("when") in seen_n:
                node(p["id"], "n-policy", "ポリシー", p.get("name"), f'#{p["id"]}')
                edge(p["when"], p["id"])
                if p.get("action"):
                    cmd(p["action"])
                    edge(p["id"], p["action"])
        if not nodes:
            return '<p class="none">ドメインイベントがない。</p>'
        return D.svg_graph(nodes, edges, "イベントの流れ", "LR", "dg-storm", node_sep=22, rank_sep=40)

    def p_flows(self):
        B = []
        tiles = []
        for fl in self.flows:
            ss = as_list(fl.get("steps"))
            c = Counter(s.get("change") for s in ss)
            tiles.append(f'<a class="flow-tile" href="#{esc(fl["id"])}" data-id="{esc(fl["id"])}"><span class="cid">{esc(fl["id"])}</span><b>{esc(fl.get("name"))}</b>'
                         f'<span class="ft-tr"><span>{esc(fl.get("trigger"))}</span><span class="ft-arrow" aria-hidden="true">↓</span><span>{esc(fl.get("outcome"))}</span></span>'
                         f'<span class="ft-meta">手順 {len(ss)}・レーン {len(as_list(fl.get("lanes")))}' + (f'・{esc(fl.get("frequency"))}' if fl.get("frequency") else "") + "</span>"
                         + self.stack([(c["new"], "c-new", "新規"), (c["changed"], "c-changed", "変更"), (c["kept"], "c-kept", "継続")], legend=False) + "</a>")
        B.append('<div class="flow-tiles">' + "".join(tiles) + "</div>")
        legend = (D.svg_bpmn_legend()
                  + '<span class="dg-legend-note">BPMN 2.0の記法による。左の縦書きの帯が担当する人やシステム（レーン）で、手順は左から右へ進む。'
                    '下や上を回って左へ戻る矢印は前の手順に戻る流れ。手順番号の後ろの「新規」「変更」は業務の変わり方を表す。</span>')
        for fl in self.flows:
            fid = fl["id"]
            ss = as_list(fl.get("steps"))
            meta = self.dl([("開始条件", esc(fl.get("trigger")) + (f' {self.ref(fl["trigger_event"])}' if fl.get("trigger_event") else "")),
                            ("成果", esc(fl.get("outcome"))), ("目標", self.refs(fl.get("goals"))), ("頻度", esc(fl.get("frequency"))),
                            ("関わる人とシステム", self.refs(fl.get("lanes"))), ("変化の要約", esc(fl.get("change_summary")))])
            fig = self.figure(self.swimlane(fl), "手順の箱を選ぶと下の表の該当行に移る。", legend)
            rows = []
            for s in ss:
                self.note(s["id"] + ".action", s.get("action"))
                self.note(s["id"] + ".description", s.get("description"))
                nxt = []
                for n in as_list(s.get("next")):
                    if not isinstance(n, dict):
                        nxt.append(f'→ {self.ref(n, False)}')
                        continue
                    cell = f'{esc(n.get("when"))} → {self.ref(n.get("to"), False)}'
                    st = n.get("state")
                    if isinstance(st, dict) and st.get("entity"):   # the branch is taken in these states
                        cell += (f'<br><span class="small">{self.ref(st["entity"])}が'
                                 f'<b>{esc("・".join(map(str, as_list(st.get("in")))))}</b></span>')
                    if n.get("rule"):
                        cell += f'<br><span class="small">{self.rule_ref(n["rule"])}</span>'
                    nxt.append(cell)
                if s.get("end"):
                    nxt.append('<span class="tag t-end">終了</span>')
                data = ""
                if s.get("reads"):
                    data += '<div><span class="lbl">参照</span>' + self.refs(s["reads"]) + "</div>"
                if s.get("writes"):
                    data += '<div><span class="lbl">更新</span>' + self.refs(s["writes"]) + "</div>"
                if s.get("event"):
                    data += f'<div><span class="lbl">イベント</span>{self.ref(s["event"])}</div>'
                tr = s.get("transition")
                if isinstance(tr, dict) and tr.get("entity"):
                    data += f'<div><span class="lbl">状態</span>{self.ref(tr["entity"])}を<b>{esc(tr.get("to"))}</b>にする</div>'
                basis = s.get("basis") or fl.get("basis")
                rows.append(([f'<span class="cid" id="{esc(s["id"])}">{esc(s["id"])}</span>',
                              f'<b>{self.autolink(s.get("action"))}</b>' + (f'<p class="muted small">{self.autolink(s.get("description"))}</p>' if s.get("description") else "")
                              + (f'<p class="muted small">提案理由：{esc(s.get("rationale"))}</p>' if s.get("rationale") else ""),
                              esc(self.lanes_name.get(s.get("lane"), s.get("lane"))), self.tag("steptype", s.get("type")) + self.tag("via", s.get("via")),
                              self.ref(s["function"]) if s.get("function") else "", data,
                              self.tag("change", s.get("change")) + self.evrefs(s.get("resolves")), "<br>".join(nxt)],
                             f'data-basis="{esc(basis)}" class="chg-{esc(s.get("change"))}"'))
            table = self.table(["ID", "手順", "担当", "種別・方法", "機能", "データ", "変化・解決する課題", "次へ"], rows, "steps-t", sortable=False)
            removed = ""
            if fl.get("removed_steps"):
                removed = '<h4 class="sub-h">廃止する手順</h4>' + self.table(["手順", "廃止の理由", "現行の根拠"], [
                    [f'<s>{esc(r.get("action"))}</s>', esc(r.get("reason")), self.ev_quotes(r.get("as_is_refs"))] for r in as_list(fl["removed_steps"])], sortable=False)
            evs = sorted({s["event"] for s in ss if s.get("event")})
            pol = [p["id"] for p in self.policies if p.get("when") in evs]
            rel = self.dl([("この業務フローで起きるイベント", self.refs(evs, empty="なし")), ("それに反応するポリシー", self.refs(pol, empty="なし"))])
            self.toc.append((fid, fl.get("name")))
            B.append(self.card(fl, esc(fl.get("name")), meta + fig + '<h4 class="sub-h">手順の詳細</h4>' + table + removed + rel, "flow"))
        self.write("flows.html", "".join(B))

    def p_functions(self):
        B = []
        tc = Counter(f.get("type") for f in self.fns)
        pc = Counter(f.get("priority") for f in self.fns)
        cc = Counter(f.get("change") for f in self.fns)
        B.append(self.kpis([(len(self.fns), "機能", f'必須 {pc["must"]}・推奨 {pc["should"]}・任意 {pc["could"]}', None)]
                           + [(n, L["ftype"].get(t, t), "", None) for t, n in sorted(tc.items(), key=lambda x: (-x[1], x[0]))]))
        B.append(self.stack([(cc["new"], "c-new", "新規"), (cc["changed"], "c-changed", "変更"), (cc["kept"], "c-kept", "継続")]))
        rows = []
        for f in self.fns:
            flows = sorted({self.flow_of[s]["id"] for s in as_list(f.get("steps")) if s in self.flow_of})
            rows.append(([f'<a class="cid" href="#{esc(f["id"])}" data-id="{esc(f["id"])}">{esc(f["id"])}</a>', f'<b>{esc(f.get("name"))}</b>',
                          esc(f.get("category")), self.tag("ftype", f.get("type")), self.autolink(f.get("summary"), None, f.get("context")),
                          self.refs(f.get("actors"), empty="―"), self.refs(flows, False, empty="補助機能" if f.get("supporting") else "―"),
                          "".join(f'<span class="ce">{self.ref(e, False)}{self.crud(v)}</span>' for e, v in (f.get("entities") or {}).items()),
                          self.tag("priority", f.get("priority")), self.tag("change", f.get("change")), self.badge(f.get("basis"))],
                         f'data-basis="{esc(f.get("basis"))}"'))
        B.append(self.section("list", "一覧", '<div class="toolbar"><input type="search" class="filter" data-filter-target="#fn-table" placeholder="機能を絞り込む" aria-label="機能を絞り込む">'
                              '<a class="btn" href="exports/functions.csv" download>CSVをダウンロード</a></div>'
                              + self.table(["ID", "機能名", "分類", "種別", "概要", "利用者", "業務フロー", "データ（CRUD）", "優先度", "変化", "根拠"], rows, "functions", filter_id="fn-table")))
        by_cat = defaultdict(list)
        for f in self.fns:
            by_cat[f.get("category") or "未分類"].append(f)
        for i, (cat, fs) in enumerate(by_cat.items()):
            cards = []
            for f in fs:
                fid = f["id"]
                self.note(fid + ".summary", f.get("summary"))
                for r in as_list(f.get("rules")):
                    if not self.is_rule(r):
                        self.note(fid + ".rules", r)
                steps = "".join(f'<li>{self.ref(s["id"], False)}<span class="muted">{esc(self.flow_of[s["id"]].get("name"))}</span>　{esc(s.get("action"))}</li>'
                                for s in self.fn_steps.get(fid, []))
                left = (f'<h4 class="sub-h">使われる手順</h4><ul class="plain">{steps}</ul>' if steps
                        else (f'<p class="notice">補助機能：{esc(f.get("supporting_reason"))}</p>' if f.get("supporting") else ""))
                if f.get("inputs"):
                    left += '<h4 class="sub-h">入力</h4>' + self.ul([esc(x) for x in as_list(f.get("inputs"))], "io")
                if f.get("outputs"):
                    left += '<h4 class="sub-h">出力</h4>' + self.ul([esc(x) for x in as_list(f.get("outputs"))], "io")
                right = ""
                if f.get("rules"):
                    right += '<h4 class="sub-h">ルール</h4><ol class="rules">' + "".join(f"<li>{self.rule_or_text(r)}</li>" for r in as_list(f.get("rules"))) + "</ol>"
                right += '<h4 class="sub-h">扱うデータ</h4><ul class="crud-list">' + "".join(f"<li>{self.crud(v)}{self.ref(e)}</li>" for e, v in (f.get("entities") or {}).items()) + "</ul>"
                if f.get("external_systems"):
                    right += f'<h4 class="sub-h">外部システム</h4>{self.refs(f.get("external_systems"))}'
                if f.get("notes"):
                    right += f'<h4 class="sub-h">補足</h4><p>{esc(f.get("notes"))}</p>'
                body = (f'<p class="def">{self.autolink(f.get("summary"), None, f.get("context"))}</p>'
                        + self.dl([("コンテキスト", self.ref(f.get("context"))), ("利用者", self.refs(f.get("actors"), empty="なし（自動）")),
                                   ("頻度", esc(f.get("frequency"))), ("目標", self.refs(f.get("goals")) if f.get("goals") else "")])
                        + f'<div class="cols2"><div>{left}</div><div>{right}</div></div>')
                aside = self.tag("ftype", f.get("type")) + self.tag("priority", f.get("priority")) + self.tag("change", f.get("change"))
                cards.append(self.card(f, esc(f.get("name")), body, "fn", aside))
            B.append(self.section(f"cat-{i + 1}", f"{cat}の機能", "".join(cards)))
        self.write("functions.html", "".join(B))

    def operations_figure(self):
        """Actors -> action types -> object types -> competency questions."""
        ot_name = {o["id"]: o.get("name") for o in self.ots}
        actor_ids, links = [], []
        acts, used_ot = [], []

        def use(o):
            if o in ot_name and o not in used_ot:
                used_ot.append(o)
        for a in self.ats:
            effs = [e for e in as_list(a.get("effects")) if isinstance(e, dict) and e]
            raised = [v for e in effs for k, v in e.items() if k == "raise"]
            sub = D.wrap("起こす：" + "・".join(self.name_of(r) for r in raised), 200, 11, 2) if raised else []
            tip = "\n".join([f'{a["id"]} {a.get("name")}（{a.get("api_name")}）'] + [f"前提：{self.rule_plain(x)}" for x in as_list(a.get("preconditions"))])
            acts.append({"id": a["id"], "kicker": f'{a["id"]}・{a.get("function", "")}', "title": D.wrap(a.get("name"), 200, 13, 2),
                         "sub": sub, "cls": "n-at", "href": f'#{a["id"]}', "tip": tip})
            for who in as_list(a.get("actors")) or ["SYS"]:
                if who not in actor_ids:
                    actor_ids.append(who)
                links.append({"a": who, "b": a["id"], "cls": "lk-actor"})
            kinds = {}
            for e in effs:
                (k, v), = e.items()
                if k in ("create", "modify", "delete") and v in ot_name:
                    kinds.setdefault(v, set()).add(k)
            for v, ks in kinds.items():
                use(v)
                links.append({"a": a["id"], "b": v, "cls": "lk-create" if "create" in ks else "lk-modify"})
        qs = []
        for q in self.cqs:
            path = [x for x in as_list(q.get("path")) if x in ot_name]
            ok = bool(q.get("answerable")) and bool(path)
            qs.append({"id": q["id"], "kicker": q["id"] + ("" if ok else "・いまは答えられない"), "title": D.wrap(q.get("question"), 200, 13, 3),
                       "sub": [] if ok else D.wrap(q.get("reason", ""), 200, 11, 2), "cls": "n-cq" if ok else "n-cq-no", "href": f'#{q["id"]}'})
            for o in ([path[0], path[-1]] if ok else []):
                use(o)
                if not any(l["a"] == o and l["b"] == q["id"] for l in links):
                    links.append({"a": o, "b": q["id"], "cls": "lk-read"})
        actors = [{"id": i, "title": D.wrap(self.system if i == "SYS" else self.name_of(i), 200, 13, 2), "kicker": "" if i == "SYS" else i,
                   "cls": "n-actor", "href": "" if i == "SYS" else f"actors.html#{i}"} for i in actor_ids]
        ots = [{"id": o, "kicker": o, "title": D.wrap(ot_name[o], 200, 13, 2), "cls": "n-ot", "href": f"#{o}"}
               for o in sorted(used_ot)]
        cols = [{"title": "実行者", "items": actors}, {"title": "アクション型", "items": acts},
                {"title": "オブジェクト型", "items": ots}, {"title": "コンピテンシー質問", "items": qs}]
        legend = D.svg_line_legend([("lk-actor", "実行する"), ("lk-create", "作成する"), ("lk-modify", "変更する"), ("lk-read", "質問の起点と答え")])
        return self.figure(D.svg_columns(cols, links, "操作と問い合わせの図", "dg-onto"),
                           "左から、実行者、アクション型、作成・変更されるオブジェクト型、それを読む質問。質問は起点と答えのオブジェクト型に結び、途中のたどり方は下の「コンピテンシー質問」にある。"
                           "点線の赤い箱は、いまのモデルでは答えられない質問。箱を選ぶと詳細に移る。", '<span class="dg-legend-svg">' + legend + "</span>")

    def p_ontology(self):
        B = []
        if self.ats or self.cqs:
            B.append(self.section("operations", "操作と問い合わせ", self.operations_figure(),
                                  "オブジェクト型そのものの形は概念データモデルと同じなので、ここでは誰がどのアクションで何を作り・変え、どの質問がそれを読むかを示す。"))
        cards = []
        for o in self.ots:
            oid = o["id"]
            props = self.table(["プロパティ", "api_name", "型", "値・参照先"], [
                [esc(p.get("name")) + (' <span class="tag">表示名</span>' if p.get("name") == o.get("title_property") else ""), f'<code>{esc(p.get("api_name"))}</code>', esc(p.get("type")),
                 self.words(p.get("values")) or (self.ref(p["target"]) if p.get("target") else "")]
                for p in as_list(o.get("properties")) if isinstance(p, dict)], sortable=False)
            outl = [l for l in self.lts if l.get("from") == oid]
            inl = [l for l in self.lts if l.get("to") == oid]
            links = self.ul([f'{esc(o.get("name"))}は{self.ref(l.get("to"))}を<b>{esc(l.get("name"))}</b>（{esc(l.get("cardinality"))}）' for l in outl]
                            + [f'{esc(o.get("name"))}は{self.ref(l.get("from"))}に<b>{esc(l.get("inverse_name") or l.get("name"))}</b>' for l in inl], "plain")
            acts = [a["id"] for a in self.ats if any(isinstance(x, dict) and oid in x.values() for x in as_list(a.get("effects")))]
            body = (self.dl([("api_name", f'<code>{esc(o.get("api_name"))}</code>'), ("エンティティ", self.ref(o.get("entity"))), ("上位型", self.ref(o["is_a"]) if o.get("is_a") else ""),
                             ("作成・変更するアクション", self.refs(acts, empty="なし"))])
                    + f'<div class="cols2"><div><h4 class="sub-h">プロパティ</h4>{props}</div><div><h4 class="sub-h">リンク</h4>{links or "<p class=none>なし</p>"}</div></div>')
            cards.append(self.card(o, esc(o.get("name")), body, "ot"))
        B.append(self.section("object-types", "オブジェクト型", "".join(cards)))
        rows = [([f'<span id="{esc(l["id"])}" class="cid">{esc(l["id"])}</span>', self.ref(l.get("from")), f'<b>{esc(l.get("name"))}</b>', esc(l.get("inverse_name")),
                  self.ref(l.get("to")), esc(l.get("cardinality")), self.ref(l.get("relationship"), False)], f'data-basis="{esc(l.get("basis"))}"') for l in self.lts]
        B.append(self.section("link-types", "リンク型", self.table(["ID", "主体", "リンク", "逆方向", "相手", "多重度", "関連"], rows)))

        def eff(e):
            if not isinstance(e, dict) or not e:
                return ""
            (k, v), = e.items()
            return f'<span class="eff eff-{esc(k)}">{ {"create": "作成", "modify": "変更", "delete": "削除", "raise": "発行"}.get(k, k)}</span>{self.ref(v)}'

        cards = []
        for a in self.ats:
            body = self.dl([("api_name", f'<code>{esc(a.get("api_name"))}</code>'), ("機能", self.ref(a.get("function"))), ("実行者", self.refs(a.get("actors"), empty="システム")),
                            ("パラメータ", self.words(a.get("parameters"))), ("事前条件", self.ul([self.rule_or_text(x, link_terms=False) for x in as_list(a.get("preconditions"))], "plain")),
                            ("効果", '<div class="effs">' + "".join(f"<div>{eff(e)}</div>" for e in as_list(a.get("effects"))) + "</div>")])
            cards.append(self.card(a, esc(a.get("name")), body, "at"))
        B.append(self.section("action-types", "アクション型", '<div class="grid2">' + "".join(cards) + "</div>"))
        items = []
        for q in self.cqs:
            self.note(q["id"] + ".question", q.get("question"))
            if q.get("answerable"):
                chain = [f'<span class="hop">{esc(self.name_of(x))}</span>' if i % 2 else self.ref(x) for i, x in enumerate(as_list(q.get("path")))]
                ans = '<div class="path">' + "".join(chain) + "</div>"
                a = q.get("answer") if isinstance(q.get("answer"), dict) else {}
                if a:
                    self.note(q["id"] + ".answer.expected", a.get("expected"))
                    ans += self.cq_answer(a) + self.cq_cases(q)
            else:
                ans = f'<p class="notice">いまのモデルでは答えられない。{esc(q.get("reason"))} {self.ref(q.get("question_ref")) if q.get("question_ref") else ""}</p>'
            items.append(f'<li class="cq{" no" if not q.get("answerable") else ""}" id="{esc(q["id"])}" data-basis="{esc(q.get("basis"))}">'
                         f'<div class="cq-q"><span class="cid">{esc(q["id"])}</span><b>{esc(q.get("question"))}</b>{self.refs(q.get("goals"), False)}</div>{ans}</li>')
        n_no = sum(1 for q in self.cqs if not q.get("answerable"))
        B.append(self.section("cq", "コンピテンシー質問", self.kpis([(len(self.cqs) - n_no, "答えられる質問", "", None), (n_no, "答えられない質問", "モデルの穴", None, "warn" if n_no else "")])
                              + '<ol class="cqs">' + "".join(items) + "</ol>", "利用者がデータに尋ねる質問と、それに答えるオブジェクトとリンクのたどり方。"))
        self.write("ontology.html", "".join(B))

    def cq_answer(self, a):
        """A competency question's answer in words: the values, how they are combined and per what, as of when,
        narrowed how, and what a right answer looks like."""
        agg = a.get("aggregate") or "list"
        how = [] if agg == "list" else [{"count": "件数", "sum": "合計", "min": "最小値", "max": "最大値", "avg": "平均"}.get(agg, agg) + "を求める"]
        if a.get("group_by"):
            how.append(f'{self.cq_props(a.get("group_by"))}ごとに答える')
        filters = [f'{self.prop_ref(f.get("property"))}：{esc(f.get("condition"))}'
                   + (f' <span class="muted small">とる値</span>{self.words([self.cq_value(v) for v in as_list(f.get("values"))])}' if f.get("values") else "")
                   for f in as_list(a.get("filters")) if isinstance(f, dict)]
        return self.dl([("答えになる値", "、".join(self.prop_ref(p) for p in as_list(a.get("properties")))),
                        ("求め方", "。".join(how)),
                        ("時点", f'{self.prop_ref(a["at"])}が問う時点以前のものだけを数える' if a.get("at") else ""),
                        ("絞り込む条件", "<br>".join(filters)),
                        ("期待する答え", esc(a.get("expected")) if a.get("expected") else "")])

    def cq_props(self, refs):
        """OT-005.品目, OT-005.所有者 as the object type chip once and the property names after it."""
        groups = []
        for r in as_list(refs):
            m = re.match(r"^(OT-\d{3,})\.(.+)$", str(r))
            ot, name = (m.group(1), m.group(2)) if m else (None, str(r))
            if groups and groups[-1][0] == ot:
                groups[-1][1].append(name)
            else:
                groups.append((ot, [name]))
        return "、".join((f"{self.ref(ot)}の" if ot else "") + "・".join(f"<b>{esc(n)}</b>" for n in names) for ot, names in groups)

    def cq_cases(self, q):
        """Each case of a competency question as a small table: the objects it gives, the answer it expects, and
        whether the validator got that answer from them (合格 / 不合格) or could not compute it (手で確かめる, with why)."""
        results = as_list((self.report.get("cq_cases") or {}).get(q["id"]))
        out = []
        for i, c in enumerate([c for c in as_list(q.get("cases")) if isinstance(c, dict)]):
            r = results[i] if i < len(results) and isinstance(results[i], dict) else {}
            given = [g for g in as_list(c.get("given")) if isinstance(g, dict)]
            cols = []
            for g in given:
                cols += [k for k in (g.get("values") or {}) if k not in cols]
            rows = [[self.ref(g.get("type"))] + [esc(self.cq_value((g.get("values") or {})[k])) if k in (g.get("values") or {})
                                                 else '<span class="none">―</span>' for k in cols] for g in given]
            data = self.table(["型"] + [esc(k) for k in cols], rows, "cq-given", sortable=False) if given else '<span class="none">なし</span>'
            if r.get("result") == "pass":
                verdict = '<span class="badge s-reviewed cq-pass">合格</span>'
            elif r.get("result") == "fail":
                verdict = f'<span class="badge s-retired cq-fail">不合格</span> 与えたデータからは {esc(self.cq_value(r.get("computed")) or "該当なし")}'
            else:
                verdict = '<span class="tag cq-manual">手で確かめる</span>' + (f' <span class="muted small">{esc(r["reason"])}</span>' if r.get("reason") else "")
            out.append(f'<div class="cq-case"><h4 class="sub-h">確かめる例：{esc(c.get("name"))}</h4>'
                       + self.dl([("問う時点", esc(self.cq_value(c.get("at")))), ("与えるデータ", data),
                                  ("期待する答え", esc(self.cq_value(c.get("expected")))), ("判定", verdict)]) + "</div>")
        return "".join(out)

    @staticmethod
    def cq_value(v):
        """A value of a case as written: whole numbers without .0, dates and times in ISO form, lists joined."""
        if isinstance(v, list):
            return "、".join(Site.cq_value(x) for x in v)
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        if isinstance(v, dt.datetime):
            return v.isoformat(timespec="seconds" if v.second else "minutes")
        if isinstance(v, dt.date):
            return v.isoformat()
        return "" if v is None else str(v)

    def p_traceability(self):
        B = []
        ov = self.ov
        problems, goals = as_list(ov.get("problems")), as_list(ov.get("goals"))
        fl_fn = defaultdict(set)
        for f in self.flows:
            for s in as_list(f.get("steps")):
                if s.get("function"):
                    fl_fn[f["id"]].add(s["function"])
        g_cov = sum(1 for g in goals if any(g.get("id") in as_list(f.get("goals")) for f in self.flows))
        p_cov = sum(1 for p in problems if any(p.get("id") in as_list(g.get("problems")) for g in goals))
        f_cov = sum(1 for f in self.fns if self.fn_steps.get(f["id"]) or f.get("supporting"))
        e_cov = sum(1 for e in self.ents if any(e["id"] in (f.get("entities") or {}) for f in self.fns))
        q_cov = sum(1 for q in self.cqs if q.get("answerable"))
        B.append(self.kpis([(f"{pct(p_cov, len(problems))}%", "課題 → 目標", f"{p_cov}/{len(problems)}", None),
                            (f"{pct(g_cov, len(goals))}%", "目標 → 業務フロー", f"{g_cov}/{len(goals)}", None),
                            (f"{pct(f_cov, len(self.fns))}%", "機能 → 手順", f"{f_cov}/{len(self.fns)}", None),
                            (f"{pct(e_cov, len(self.ents))}%", "エンティティ → 機能", f"{e_cov}/{len(self.ents)}", None),
                            (f"{pct(q_cov, len(self.cqs))}%", "答えられる質問", f"{q_cov}/{len(self.cqs)}", None)]))
        cols = [{"title": "課題", "items": [{"id": p["id"], "label": p.get("statement"), "href": self.href(p["id"])} for p in problems]},
                {"title": "目標", "items": [{"id": g["id"], "label": g.get("statement"), "href": self.href(g["id"])} for g in goals]},
                {"title": "業務フロー", "items": [{"id": f["id"], "label": f.get("name"), "href": self.href(f["id"])} for f in self.flows]},
                {"title": "機能", "items": [{"id": f["id"], "label": f.get("name"), "href": self.href(f["id"])} for f in self.fns]},
                {"title": "エンティティ", "items": [{"id": e["id"], "label": e.get("name"), "href": self.href(e["id"])} for e in self.ents]}]
        links = [(p, g["id"]) for g in goals for p in as_list(g.get("problems"))]
        links += [(g, f["id"]) for f in self.flows for g in as_list(f.get("goals"))]
        links += [(fid, fn) for fid, fns in fl_fn.items() for fn in sorted(fns)]
        links += [(f["id"], e) for f in self.fns for e in (f.get("entities") or {})]
        B.append(self.section("trace", "つながりの全体像", self.figure(D.svg_trace(cols, links, "課題からデータまでのつながり"),
                                                                 "箱にマウスを重ねると、その項目につながる経路だけを強調する。箱を選ぶと詳細に移る。")))

        def matrix(rows_ids, cols_ids, cell, corner):
            head = [corner] + [self.ref(c, False) for c in cols_ids]
            rows = [[self.ref(r)] + [cell(r, c) for c in cols_ids] for r in rows_ids]
            return self.table(head, rows, "matrix", sortable=False)

        crud = {f["id"]: f.get("entities") or {} for f in self.fns}
        fl_goal = {f["id"]: set(as_list(f.get("goals"))) for f in self.flows}
        B.append(self.section("goal-flow", "目標 × 業務フロー", matrix([g["id"] for g in goals], [f["id"] for f in self.flows],
                                                                 lambda g, f: '<span class="dot" title="対応あり">●</span>' if g in fl_goal[f] else "", "目標＼業務フロー")))
        B.append(self.section("flow-fn", "業務フロー × 機能", matrix([f["id"] for f in self.flows], [f["id"] for f in self.fns],
                                                               lambda fl, fn: '<span class="dot">●</span>' if fn in fl_fn[fl] else "", "業務フロー＼機能")))
        B.append(self.section("fn-entity", "機能 × エンティティ（CRUD）", matrix([f["id"] for f in self.fns], [e["id"] for e in self.ents],
                                                                       lambda fn, e: self.crud(crud[fn].get(e, "")) if crud[fn].get(e) else "", "機能＼エンティティ")
                              + '<p class="legend-line"><span class="crud"><b class="cr-C">C</b></span>作成　<span class="crud"><b class="cr-R">R</b></span>参照　'
                                '<span class="crud"><b class="cr-U">U</b></span>更新　<span class="crud"><b class="cr-D">D</b></span>削除</p>'))
        by_file = defaultdict(list)
        for w in as_list(self.report.get("warnings")):
            m = re.match(r"WARN\s+(\S+):\s*(\S+):\s*(.*)", w)
            if m:
                by_file[m.group(1)].append((m.group(2), m.group(3)))
        inner = "".join(f'<details class="warn-g"><summary>{esc(f)}（{len(ws)}）</summary><ul class="warnings">'
                        + "".join(f"<li>{self.ref(i, False) if i in self.items else esc(i)} {self.idlinks(msg)}</li>" for i, msg in ws) + "</ul></details>"
                        for f, ws in by_file.items()) or "<p>警告はない。</p>"
        B.append(self.section("warnings", "検証の警告", inner, "validate.py が出した警告。修正するか、残す理由を確かめる。"))
        self.write("traceability.html", "".join(B))

    def idlinks(self, text):
        return re.sub(r"(?<![\w-])((?:BF-\d{2,}-S\d{2,})|(?:EV-(?:\d{3,}|USER)-\d{4,})|(?:[A-Z]{1,2}-\d{2,}))(?![\w-])",
                      lambda m: self.ref(m.group(1), False) if m.group(1) in self.items else m.group(1), esc(text))

    def not_applied(self, q):
        """Items a question affects that do not cite its answer yet: the answer is still to be worked in."""
        ans = q.get("answer_evidence")
        if q.get("status") != "answered" or not ans:
            return []
        return [a for a in as_list(q.get("affects")) if a in self.items and ans not in set(self.walk_ids(self.items[a][1]))]

    def p_issues(self):
        B = []
        qs = self.questions
        st = Counter((q.get("status"), q.get("severity")) for q in qs)
        B.append(self.kpis([(st[("open", "blocking")], "要回答", "設計を進めるのに必要", "#open", "warn" if st[("open", "blocking")] else ""),
                            (st[("open", "expected")], "未決（想定内）", "後で決めてよい", "#open"),
                            (sum(v for (s, _), v in st.items() if s == "assumed"), "仮定で進行", "前提として扱う", "#assumed"),
                            (sum(v for (s, _), v in st.items() if s in ("answered", "closed")), "回答済み", "", "#answered")]))
        model_text = {iid: json.dumps(it, ensure_ascii=False, default=str) for iid, (k, it) in self.items.items() if k not in ("evidence", "source", "question")}
        pending = {q["id"]: todo for q in qs if (todo := self.not_applied(q))}

        def qcard(q):
            qid = q["id"]
            related = sorted(i for i, t in model_text.items() if re.search(rf"(?<![\w-]){re.escape(qid)}(?![\w-])", t))
            affects = [a for a in as_list(q.get("affects")) if isinstance(a, str)]
            body = ""
            if q.get("ask") and q.get("status") == "open":
                body += f'<div class="ask"><span class="lbl">確認したいこと</span><p>{esc(q.get("ask"))}</p></div>'
            body += f'<p>{self.autolink(self.note(qid + ".detail", q.get("detail")))}</p>'
            if q.get("recommendation"):
                lbl = "仮定して進めている内容" if q.get("status") == "assumed" else "推奨"
                body += f'<div class="reco"><span class="lbl">{lbl}</span><p>{esc(q.get("recommendation"))}</p></div>'
            if q.get("answer"):
                body += (f'<div class="answer"><span class="lbl">回答</span><p>{esc(q.get("answer"))}</p>'
                         f'<p class="muted small">{esc(q.get("answered_by"))}、{esc(q.get("answered_at"))} {self.evref(q.get("answer_evidence")) if q.get("answer_evidence") else ""}</p></div>')
            todo = pending.get(qid)
            if todo:
                body += f'<p class="warnline">回答をまだ反映していない項目：{self.refs(todo)}</p>'
            if q.get("evidence"):
                body += '<h4 class="sub-h">根拠</h4>' + self.ev_quotes(q.get("evidence"))
            rel = sorted(set(related) - set(affects) | ({q["cq"]} if q.get("cq") else set()))
            rows = []
            if affects:
                rows.append(("回答しだいで見直す項目" if q.get("status") in ("open", "assumed") else "回答で見直した項目", self.refs(affects)))
            if rel:
                rows.append(("関係する設計項目", self.refs(rel, False)))
            body += self.dl(rows)
            aside = self.tag("qtype", q.get("type")) + self.tag("severity", q.get("severity")) + self.tag("qstatus", q.get("status"))
            return self.card({**q, "basis": "", "status": "draft"}, esc(q.get("topic")), body, f'issue sev-{esc(q.get("severity"))} st-{esc(q.get("status"))}', aside, kicker="")

        order = {"blocking": 0, "expected": 1}
        for anchor, title, items in (("open", "未決事項", [q for q in qs if q.get("status") == "open"]),
                                     ("assumed", "仮定で進めている事項", [q for q in qs if q.get("status") == "assumed"]),
                                     ("answered", "回答済み・完了", [q for q in qs if q.get("status") in ("answered", "closed")])):
            items = sorted(items, key=lambda q: (order.get(q.get("severity"), 9), q.get("id")))
            B.append(self.section(anchor, title, "".join(qcard(q) for q in items) or '<p class="none">なし</p>'))
        aggs = [a for a in self.aggs if a.get("review") == "required"]
        proposed = [(i, k, it) for i, (k, it) in self.items.items() if isinstance(it, dict) and it.get("basis") == "proposed"]
        inferred = [i for i, (k, it) in self.items.items() if isinstance(it, dict) and it.get("basis") == "inferred" and k != "evidence"]
        ch = self.report.get("evidence_changes") or {}
        changed = ""
        if ch:
            detail = ch.get("rereview_detail") if isinstance(ch.get("rereview_detail"), dict) else {}

            def why(i):
                """What changed in a reviewed item since the user approved it (validate.py compares it with its own record)."""
                d = detail.get(i) if isinstance(detail.get(i), dict) else {}
                parts = [p for p in (
                    f'根拠 {self.evrefs(as_list(d.get("evidence")))} が訂正・削除された' if d.get("evidence") else "",
                    f'根拠が追加された資料 {self.refs(d.get("sources"), False)}' if d.get("sources") else "",
                    f'手順 {self.refs(d.get("steps"), False)} が変わった' if d.get("steps") else "",
                    "項目 " + "・".join(f"<code>{esc(f)}</code>" for f in as_list(d.get("fields"))) + " が変わった" if d.get("fields") else "") if p]
                return self.ref(i) + ("：" + "、".join(parts) if parts else "")
            n = [len(as_list(ch.get(k))) for k in ("added", "changed", "removed")]
            rows = [("承認済みのまま見直しが必要", self.ul([why(i) for i in as_list(ch.get("rereview"))]) or '<span class="none">なし</span>')]
            if any(n):
                rows += [("訂正・削除された根拠を引く項目", self.refs(ch.get("affected"), False, empty="なし")),
                         ("根拠が追加された資料を引く項目", self.refs(ch.get("affected_by_source"), False, empty="なし")),
                         ("変わった根拠", self.evrefs(as_list(ch.get("changed")) + as_list(ch.get("added"))))]
            changed = ('<h3>承認後に変わって見直す項目</h3>'
                       + (f'<p>前回の承認のあと、根拠が追加 {n[0]}件・訂正 {n[1]}件・削除 {n[2]}件変わった。</p>' if any(n) else "")
                       + self.dl(rows))
        if pending:
            changed += '<h3>回答の反映待ち</h3>' + self.ul([f'{self.ref(qid)}：{self.refs(todo, False)}' for qid, todo in sorted(pending.items())])
        inner = (changed + '<h3>境界の確認が必要な集約</h3>' + (self.ul([self.ref(a["id"]) + f'　不変条件 {len(as_list(a.get("invariants")))}件' for a in aggs]) or '<p class="none">なし</p>')
                 + f'<h3>提案（根拠資料にない設計判断）　{len(proposed)}件</h3>'
                 + self.table(["項目", "種類", "提案理由"], [[self.ref(i), esc(KIND_LABEL.get(k, k)), esc(it.get("rationale"))] for i, k, it in proposed])
                 + f'<h3>推定（資料からの読み取り）　{len(inferred)}件</h3>'
                 + '<details><summary>一覧を開く</summary>' + self.refs(inferred) + "</details>")
        B.append(self.section("review", "レビューで見てほしいもの", inner, "推定と提案は根拠資料に直接書かれていない。正しいかを確かめてほしい。"))
        self.write("issues.html", "".join(B))

    def source_href(self, s):
        """--link-sources: a link from the site to the source file. Paths are relative to the project root
        (profile.yaml's source_root, else the folder that holds sumidashi/), whatever folder the build runs from."""
        p = s.get("path")
        if not self.args.link_sources or not isinstance(p, str) or not p or p == "conversation" or s.get("id") in self.restricted:
            return None
        if re.match(r"^https?://", p):
            return p
        sr = self.profile.get("source_root") if isinstance(self.profile, dict) else None
        base = (self.root / sr).resolve() if isinstance(sr, str) and sr.strip() else self.root.resolve().parent
        target = base / p
        return Path(os.path.relpath(target, self.final.resolve())).as_posix()

    def p_sources(self):
        B = []
        all_ev = [r for rs in self.evidence.values() for r in rs if not self.secret(r.get("id"))]
        shown_src = [s for s in self.sources if not self.secret(s.get("id"))]
        kc = Counter(s.get("kind") for s in shown_src)
        tc = Counter(r.get("tense") for r in all_ev)
        ec = Counter(r.get("kind") for r in all_ev)
        B.append(self.kpis([(len(self.sources), "資料", f'抽出済み {sum(1 for s in shown_src if s.get("status") == "extracted")}', "#inventory"),
                            (len(all_ev), "根拠の記録", f'推定 {sum(1 for r in all_ev if r.get("confidence") == "inferred")}', "#evidence")]))
        bars = '<div class="panels3">'
        for title, counter, labels in (("資料の種類", kc, L["skind"]), ("記録の時制", tc, L["tense"]), ("記録の種類", ec, L["evkind"])):
            mx = max(counter.values(), default=1)
            bars += f'<div class="panel"><h3>{title}</h3><ul class="hbars">' + "".join(
                f'<li><span class="hb-l">{esc(labels.get(k, k))}</span><span class="hb"><span style="width:{v * 100 / mx:.0f}%"></span></span><b>{v}</b></li>'
                for k, v in sorted(counter.items(), key=lambda x: (-x[1], str(x[0])))) + "</ul></div>"
        B.append(bars + "</div>")
        head = ["ID", "パス", "種類", "時制", "権威", "日付", "概要", "状態", "記録"]
        rows = []
        for s in self.sources:
            secret = self.secret(s.get("id"))
            path = esc(s.get("path"))
            href = self.source_href(s)
            if href:
                path = f'<a href="{esc(href)}">{path}</a>'
            rel_txt = "".join(f'<div class="muted small">{lbl} {self.ref(s[k], False)}</div>'
                              for k, lbl in (("derived_from", "派生元"), ("version_of", "版違い"), ("superseded_by", "新版")) if s.get(k))
            n = len(self.evidence.get(s.get("id"), []))
            cells = dict(zip(head, [
                f'<span class="cid" id="{esc(s.get("id"))}">{esc(s.get("id"))}</span>', path + rel_txt, self.tag("skind", s.get("kind")),
                self.tag("tense", s.get("tense")), esc(s.get("authority")), esc(s.get("dated") or "―"), esc(s.get("summary")),
                esc({"extracted": "抽出済み", "skipped": "対象外", "pending": "未抽出"}.get(s.get("status"), s.get("status")))
                + (f'<div class="muted small">{esc(s.get("skip_reason"))}</div>' if s.get("skip_reason") else ""),
                f'<a href="#ev-{esc(s.get("id"))}">{n}</a>' if n else "0"]))
            if secret:   # one allow-list: a restricted source in a --share build shows its ID and nothing else
                cells = {k: (v if k == "ID" else "（非公開）" if k == "パス" else "―") for k, v in cells.items()}
            rows.append([cells[k] for k in head])
        B.append(self.section("inventory", "資料一覧", self.table(head, rows)
                              + '<p class="muted small">資料と記録の YAML は sumidashi/sources/ と sumidashi/evidence/ にある。</p>'))
        parts = ['<div class="toolbar"><input type="search" class="filter" data-filter-target="#evidence-all" placeholder="根拠の記録を絞り込む" aria-label="根拠の記録を絞り込む"></div><div id="evidence-all">']
        for s in self.sources:
            sid = s.get("id")
            recs = self.evidence.get(sid, [])
            if not recs:
                continue
            hide = self.redact or sid in self.restricted
            secret = self.secret(sid)
            rows = []
            ehead = ["ID", "種類", "内容", "場所", "時制", "確度", "使われている設計項目"]
            for r in recs:
                q = "（非公開）" if hide and r.get("quote") else (f'<q>{esc(r.get("quote"))}</q>' if r.get("quote") else "")
                cells = dict(zip(ehead, [
                    f'<span id="{esc(r.get("id"))}" class="cid">{esc(r.get("id"))}</span>', esc(L["evkind"].get(r.get("kind"), r.get("kind"))),
                    esc(r.get("statement")) + (f'<div class="muted small">{q}</div>' if q else ""), esc(r.get("locator")),
                    self.tag("tense", r.get("tense")), esc(L["basis"].get(r.get("confidence"), r.get("confidence"))),
                    self.refs(sorted(self.back.get(r.get("id"), ())), False, empty="―")]))
                if secret:   # same allow-list as the inventory: ID only
                    cells = {k: (v if k == "ID" else "（非公開）" if k == "内容" else "―") for k, v in cells.items()}
                rows.append([cells[k] for k in ehead])
            parts.append(f'<div class="ev-src" id="ev-{esc(sid)}"><h3>{self.ref(sid, False)} {"（非公開）" if secret else esc(s.get("path"))}</h3>'
                         + self.table(ehead, rows, "evidence") + "</div>")
        parts.append("</div>")
        B.append(self.section("evidence", "根拠の記録", "".join(parts)))
        self.write("sources.html", "".join(B))

    # ================================================================ data.js, exports
    def data_js(self):
        docs = []
        for iid, (kind, it) in self.items.items():
            # restricted evidence (and, in a --share build, restricted sources) are found by ID only
            if (kind == "evidence" and it.get("source") in self.restricted) or self.secret(iid):
                docs.append({"id": iid, "g": KIND_LABEL.get(kind, kind), "t": iid, "s": "非公開の資料" if kind == "source" else "非公開の資料にある根拠",
                             "b": "", "x": "", "u": self.href(iid)})
                continue
            summary =(it.get("definition") or it.get("description") or it.get("summary") or it.get("responsibility") or it.get("role")
                       or it.get("indicator") or it.get("detail") or it.get("outcome") or it.get("then") or it.get("exchanges") or "")
            if kind == "step":
                fl = self.flow_of.get(iid, {})
                summary = f'{fl.get("name", "")}／{self.lanes_name.get(it.get("lane"), it.get("lane"))}' + (f'：{it["description"]}' if it.get("description") else "")
            elif kind == "evidence":
                src = self.items.get(it.get("source"), ("", {}))[1]
                summary = f'{src.get("path", it.get("source"))}・{it.get("locator")}'
            elif kind == "goal":
                summary = f'指標：{it.get("indicator") or "未設定"}'
            extra = [it.get("reading"), " ".join(as_list(it.get("aliases"))), it.get("definition"), it.get("description"), it.get("summary"),
                     it.get("statement"), it.get("detail"), it.get("responsibility"), it.get("en"), it.get("api_name"), it.get("category"), it.get("role")]
            docs.append({"id": iid, "g": KIND_LABEL.get(kind, kind), "t": self.name_of(iid) or iid, "s": str(summary)[:160],
                         "b": it.get("basis", ""), "x": " ".join(str(x) for x in extra if x), "u": self.href(iid)})
        data = {"docs": docs, "dgcss": D.DIAGRAM_CSS}
        js = "window.SUMIDASHI = " + json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + ";\n"
        js = js.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        write_text(self.out / "assets" / "data.js", js)

    def exports(self):
        ex = self.out / "exports"
        ex.mkdir(exist_ok=True)
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(["ID", "機能名", "分類", "コンテキスト", "種別", "概要", "利用者", "業務フロー手順", "データ（CRUD）", "入力", "出力", "ルール",
                    "外部システム", "優先度", "新規／変更", "根拠", "状態"])
        for f in self.fns:
            w.writerow([f.get("id"), f.get("name"), f.get("category"), f.get("context"), L["ftype"].get(f.get("type"), f.get("type")),
                        f.get("summary"), " ".join(as_list(f.get("actors"))), " ".join(as_list(f.get("steps"))),
                        " ".join(f"{k}:{v}" for k, v in (f.get("entities") or {}).items()), "／".join(as_list(f.get("inputs"))),
                        "／".join(as_list(f.get("outputs"))), "／".join(self.rule_plain(r) for r in as_list(f.get("rules"))), " ".join(as_list(f.get("external_systems"))),
                        L["priority"].get(f.get("priority"), f.get("priority")), L["change"].get(f.get("change"), f.get("change")),
                        L["basis"].get(f.get("basis"), f.get("basis")), L["status"].get(f.get("status"), f.get("status"))])
        # UTF-8 with BOM so that Excel opens Japanese correctly.
        (ex / "functions.csv").write_bytes(("\ufeff" + buf.getvalue()).encode("utf-8"))
        onto = {"object_types": self.ots, "link_types": self.lts, "action_types": self.ats}
        write_text(ex / "ontology.json", json.dumps(onto, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    def restricted_only(self):
        """Design items (and questions) whose cited evidence comes only from restricted sources."""
        out = []
        for iid, (kind, it) in self.items.items():
            if kind in ("source", "evidence"):
                continue
            ev = [e for k in ("refs", "as_is_refs", "evidence", "answer_evidence") for e in as_list(it.get(k))
                  if isinstance(e, str) and self.items.get(e, ("",))[0] == "evidence"]
            if ev and all(self.source_of(e) in self.restricted for e in ev):
                out.append(iid)
        return sorted(out)

    def warn_restricted_text(self):
        """Model text is not scrubbed; tell the user which items to read before the site leaves the team."""
        ids = self.restricted_only()
        if ids:
            more = f" ほか{len(ids) - 12}件" if len(ids) > 12 else ""
            print(f"WARN  制限付き資料だけを根拠にする項目 {len(ids)}件: {' '.join(ids[:12])}{more}。説明文は伏せていない。共有する前に書き方を確かめる")

    # ================================================================ lint
    def collect_model_texts(self):
        skip = {"id", "refs", "basis", "status", "api_name", "en", "reading", "aliases", "avoid", "kind", "type", "change",
                "priority", "cardinality", "relation", "classification", "direction", "via", "review", "lane", "lanes",
                "path", "values", "rationale", "affects"}
        refs_only = {"properties", "property"}   # in cq.yaml answers: OT-xxx.名前 references, not prose
        for name in ("overview", "glossary", "concepts", "domain", "flows", "functions", "ontology", "cq", "narrative"):
            found = []

            def walk(o, where):
                if isinstance(o, dict):
                    for k, v in o.items():
                        if k in skip or (k in refs_only and all(isinstance(x, str) for x in as_list(v))):
                            continue
                        walk(v, f"{o['id']}.{k}" if o.get("id") else f"{where}.{k}")
                elif isinstance(o, list):
                    for v in o:
                        walk(v, where)
                elif isinstance(o, str) and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", o):
                    found.append((f"{name}.yaml:{where}", o))

            walk(self.y(f"model/{name}.yaml"), name)
            yield from found

    def run_lint(self):
        hits, texts = [], list(self.collect_model_texts())
        for where, text in texts:
            for rule, rx in LINT_RULES:
                m = rx.search(text)
                if m:
                    hits.append(f"{where}: [{rule}] …{text[max(0, m.start() - 12):m.end() + 12]}…")
            for sent in re.split(r"(?<=。)", text):
                if len(sent) > 80:
                    hits.append(f"{where}: [文が長い {len(sent)}字] {sent[:40]}…")
                if sent.count("、") > 3:
                    hits.append(f"{where}: [読点が多い {sent.count('、')}個] {sent[:40]}…")
            if self.style == "dearu" and re.search(r"(です|ます|でした|ました)。", text):
                hits.append(f"{where}: [文体の混在（である調の指定）] {text[:40]}…")
            if self.style == "desumasu" and re.search(r"(である|だ)。", text):
                hits.append(f"{where}: [文体の混在（です・ます調の指定）] {text[:40]}…")
        if not self.share:   # both files hold the model's full text: never in a build that leaves the team
            write_text(self.out / "_lint.txt", f"# sumidashi lint ({len(hits)} hits). Triage each hit: rewrite the sentence, or note why the rule misfires.\n"
                       + "\n".join(hits) + "\n")
            write_text(self.out / "_lint_text.md", "\n\n".join(f"<!-- {w} -->\n{t}" for w, t in texts) + "\n")
        return len(hits)

    # ================================================================ link check
    def link_check(self):
        anchors, problems = {}, []
        page_names = {f for f, _ in PAGES}   # a href to one of these is a generated page; any other is a source link
        for f, _ in PAGES:
            s = (self.out / f).read_text(encoding="utf-8")
            ids = re.findall(r'\sid="([^"]+)"', s)
            anchors[f] = set(ids)
            for dup in sorted(k for k, n in Counter(ids).items() if n > 1):
                problems.append(f"{f}: 同じ id が複数ある: {dup}")
        for f, _ in PAGES:
            s = (self.out / f).read_text(encoding="utf-8")
            for href in re.findall(r'href="([^"]+)"', s):
                if href.startswith(("http:", "https:", "mailto:", "assets/", "exports/")):
                    continue
                href = html.unescape(href)
                page, _, frag = href.partition("#")
                page = page or f
                if page not in anchors:
                    if self.args.link_sources and page not in page_names:
                        # a link to a source file or folder, written for the final site/ folder
                        if not os.path.exists(os.path.normpath(os.path.join(self.final.resolve(), page))):
                            problems.append(f"{f}: 資料ファイルがない: {href}")
                        continue
                    problems.append(f"{f}: リンク先のページがない: {href}")
                elif frag and frag not in anchors[page]:
                    problems.append(f"{f}: リンク先のアンカーがない: {href}")
        for p in ("exports/functions.csv", "assets/data.js", "assets/site.js", "assets/site.css", "assets/diagrams.css"):
            if not (self.out / p).exists():
                problems.append(f"{p} がない")
        return sorted(set(problems))

    # ================================================================ main
    def validate(self):
        """Run validate.py on the model first: a site built from a model with errors spreads broken links.
        The site is then built from what the validator loaded (self.v), never from a second read of the YAML."""
        V = load_validator()
        self.stage = self.args.stage or V.highest_stage(self.root)
        mdir = self.root / "model"
        ahead = [n for st, n in V.STAGE_FILES if st > self.stage and (mdir / n).exists()]
        if ahead and not self.args.stage:
            # a later stage's file next to a missing one: more likely a lost file than a model at an earlier stage
            last = max(st for st, n in V.STAGE_FILES if n in ahead)
            missing = [f"model/{n}" for st, n in V.STAGE_FILES if st <= last and not (mdir / n).exists()]
            partial = f"か、ステージ{self.stage}までのビルドのつもりなら --stage {self.stage} を付けて実行する" if self.stage else ""
            print(f"ステージ{self.stage + 1}以降のファイル（{'、'.join(ahead)}）があるのに {'、'.join(missing)} がない。"
                  f"ないファイルを足す{partial}（ビルドしない。site/ は前回のまま）")
            return False
        if not self.stage:
            print(f"{self.root / 'model' / 'overview.yaml'} がない。sumidashi-modeling でモデルを作ってからビルドする")
            return False
        v = self.v = V.Validator(self.root, self.stage)
        v.run()
        v.write_report()
        self.report = v.report()
        for line in v.errors:
            print(line)
        print(f"validate stage {self.stage}: errors {len(v.errors)}, warnings {len(v.warnings)}")
        if v.errors:
            print("検証エラーがあるのでビルドしない（site/ は前回のまま）。sumidashi-modeling で直してから再実行する")
            return False
        return True

    def build(self):
        if self.args.date:
            self.date = self.args.date
        elif os.environ.get("SOURCE_DATE_EPOCH"):
            self.date = dt.datetime.fromtimestamp(int(os.environ["SOURCE_DATE_EPOCH"]), dt.timezone.utc).strftime("%Y-%m-%d")
        else:
            self.date = dt.date.today().isoformat()
        assets = next((p for p in (HERE / "assets", HERE.parent / "assets") if (p / "site.css").exists()), None)
        if not assets:
            sys.exit("assets/site.css が見つからない。スキルの assets/ を build.py の隣（assets/）にコピーする。")
        if not self.validate():
            return 1
        self.load()
        self.build_autolinker()
        if self.out.exists():
            shutil.rmtree(self.out)
        (self.out / "assets").mkdir(parents=True)
        for name in ("site.css", "site.js"):
            shutil.copyfile(assets / name, self.out / "assets" / name)
        write_text(self.out / "assets" / "diagrams.css", D.DIAGRAM_CSS.lstrip())
        for fn in (self.p_index, self.p_actors, self.p_changes, self.p_glossary, self.p_data_model, self.p_domain,
                   self.p_flows, self.p_functions, self.p_ontology, self.p_traceability, self.p_issues, self.p_sources):
            fn()
        self.data_js()
        self.exports()
        n_lint = self.run_lint()
        name = self.final.name
        if self.share:
            self.warn_restricted_text()
        problems = self.link_check()
        for p in problems:
            print(f"LINK  {p}")
        if problems:
            print(f"link problems {len(problems)}: {name}/ は前回のまま。今回の出力は {self.out} にある")
            return 1
        try:   # swap in the checked output
            old = self.root / (name + ".old")
            if old.exists():
                shutil.rmtree(old)
            moved = self.final.exists()
            if moved:
                self.final.rename(old)
            try:
                self.out.rename(self.final)
            except OSError:
                if moved:   # put the previous site back where it was
                    old.rename(self.final)
                raise
            shutil.rmtree(old, ignore_errors=True)
        except OSError as e:
            print(f"{name}/ を置き換えられない（{e}）。前回の {name}/ はそのまま。開いているプログラムを閉じて再実行する。今回の出力は {self.out} にある")
            return 1
        print(f"built {self.final} ({len(PAGES)} pages, stage {self.stage}); lint hits {n_lint}"
              + ("" if self.share else " -> site/_lint.txt") + "; link problems 0")
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", default="sumidashi")
    ap.add_argument("--stage", type=int, choices=range(1, 8), help="validate and build up to this stage (default: the last stage whose files all exist; "
                    "refused when a later stage's file exists while one before it is missing)")
    ap.add_argument("--date", help="date shown in the header (YYYY-MM-DD)")
    ap.add_argument("--redact-quotes", action="store_true", help="leave evidence quotes out of the HTML")
    ap.add_argument("--share", action="store_true", help="for a site that leaves the team: written to site-share/, no quotes, restricted sources by ID only")
    ap.add_argument("--link-sources", action="store_true", help="link source paths to the raw files (relative to the project root)")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except AttributeError:
            pass
    args = ap.parse_args()
    if args.share and args.link_sources:
        ap.error("--share と --link-sources は同時に使えない（共有するサイトに手元の資料へのリンクは載せない）")
    root = Path(args.root)
    if not (root / "model").is_dir():
        sys.exit(f"{root / 'model'} がない")
    sys.exit(Site(root, args).build())


if __name__ == "__main__":
    main()
