#!/usr/bin/env python3
"""End-to-end and regression tests for the sumidashi skills.

Usage: python tests/run_tests.py
Runs against tests/sample-project/sumidashi (never modified; mutations use a temp copy):
  1. check_intake.py --final passes
  2. validate.py passes at every stage 1-7
  3. each mutation below makes validate.py report the expected message
  4. build.py exits 0, is byte-deterministic, writes a BOM CSV and escapes HTML
"""
import datetime as dt
import hashlib
import html
import os
import re
import shutil
import xml.etree.ElementTree as ET
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "sample-project" / "sumidashi"
CHECK = ROOT / "sumidashi-intake" / "scripts" / "check_intake.py"
VALIDATE = ROOT / "sumidashi-modeling" / "scripts" / "validate.py"
BUILD = ROOT / "sumidashi-docs" / "scripts" / "build.py"
results = []


def run(*args, cwd=None):
    r = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def report(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name)
    if not ok and detail:
        print("     " + detail[:2000].replace("\n", "\n     "))


def ld(p):
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def dump(p, d):
    with open(p, "w", encoding="utf-8") as fh:
        yaml.safe_dump(d, fh, allow_unicode=True, sort_keys=False)


def step(flows, sid):
    return next(s for f in flows for s in f["steps"] if s["id"] == sid)


def m_flow(sid, fn):
    def apply(m):
        fl = ld(m / "flows.yaml")
        fn(step(fl, sid))
        dump(m / "flows.yaml", fl)
    return apply


def m_file(name, fn):
    def apply(m):
        p = m / name if (m / name).exists() else m.parent / name
        d = ld(p)
        fn(d)
        dump(p, d)
    return apply


def both(*fs):
    def apply(m):
        for f in fs:
            f(m)
    return apply


def no_exit_loop(fl):
    """BF-01: S05 becomes a third branch of S03, and both branches of S07 go back to S04: S04 and S07 can never finish."""
    s = {x["id"]: x for f in fl for x in f["steps"]}
    s["BF-01-S03"]["next"].append({"when": "即時発行", "to": "BF-01-S05"})
    for b in s["BF-01-S07"]["next"]:
        b["to"] = "BF-01-S04"


def write(name, text):
    def apply(m):
        (m / name).write_text(text, encoding="utf-8")
    return apply


MUTATIONS = [
    ("final step without end", "next がない", m_flow("BF-02-S02", lambda s: s.pop("end"))),
    ("end and next together", "end: true の手順に next", m_flow("BF-02-S02", lambda s: s.update(next=["BF-02-S01"]))),
    ("unreachable step", "到達できない", m_flow("BF-01-S03", lambda s: s.update(next=[{"when": "a", "to": "BF-01-S06"}, {"when": "b", "to": "BF-01-S06"}]))),
    ("system step without function", "function がない", m_flow("BF-01-S02", lambda s: s.pop("function"))),
    ("person step without via", "via", m_flow("BF-02-S01", lambda s: s.pop("via"))),
    ("decision with one branch", "2つ以上", m_flow("BF-01-S03", lambda s: s.update(next=[{"when": "a", "to": "BF-01-S06"}]))),
    ("CRUD missing a read", "entities に R がない", m_file("functions.yaml", lambda d: d[4]["entities"].pop("E-002"))),
    ("function/step mismatch", "steps にこの手順がない", m_file("functions.yaml", lambda d: d[1].update(steps=["BF-01-S03"]))),
    ("reading not hiragana", "ひらがな", m_file("glossary.yaml", lambda d: d[0].update(reading="ジュチュウ"))),
    ("entity name differs from term", "見出し語", m_file("concepts.yaml", lambda d: d["entities"][0].update(name="品目マスタ"))),
    ("link type against relationship", "一致しない", m_file("ontology.yaml", lambda d: d["link_types"][0].update({"from": "OT-003"}))),
    ("disconnected CQ path", "つながっていない", m_file("cq.yaml", lambda d: d[0].update(path=["OT-004", "LT-001", "OT-003"]))),
    ("status values differ from states", "states と一致しない",
     m_file("ontology.yaml", lambda d: next(p for p in d["object_types"][2]["properties"] if p["name"] == "状態").update(values=["発行済", "完了"]))),
    ("proposed without rationale", "rationale", m_file("functions.yaml", lambda d: d[3].pop("rationale"))),
    ("grounded without refs", "refs が空", m_file("functions.yaml", lambda d: d[0].update(refs=[]))),
    ("reference to retired item", "廃止（retired）", m_file("functions.yaml", lambda d: d[5].update(status="retired") or d[1].update(status="retired"))),
    ("unknown evidence ID", "EV-001-9999 が存在しない", m_file("functions.yaml", lambda d: d[0].update(refs=["EV-001-9999"]))),
    ("answer without evidence", "answer_evidence", m_file("questions.yaml", lambda d: d[0].pop("answer_evidence"))),
    ("alias used in text (warning)", "別名「指図」", both(
        m_file("glossary.yaml", lambda d: d[2].update(aliases=["指図"])),
        m_file("functions.yaml", lambda d: d[2].update(summary="不足分の指図を出す。"))) ),
    ("alias inside preferred term is fine", "!F-003: summary に別名", m_file("glossary.yaml", lambda d: d[2].update(aliases=["指図"]))),
    ("duplicate term without qualifier", "qualifier", m_file("glossary.yaml", lambda d: d.append(dict(d[4], id="T-099")))),
    ("event without resource", "resource とも関連していない", m_file("concepts.yaml", lambda d: d.update(
        relationships=[r for r in d["relationships"] if "E-002" not in (r["from"], r["to"])])) ),
    ("entity in two contexts", "ちょうど1つ", m_file("domain.yaml", lambda d: d["contexts"][1]["entities"].append("E-003"))),
    ("aggregate without invariant", "不変条件", m_file("domain.yaml", lambda d: d["aggregates"][0].update(invariants=[]))),
    ("malformed ID", "ID の形式が不正", m_file("functions.yaml", lambda d: d[0].update(id="F-1"))),
    ("duplicate ID", "ID が重複", m_file("functions.yaml", lambda d: d[1].update(id="F-001"))),
    ("question prefix/type mismatch", "type は", m_file("questions.yaml", lambda d: d[1].update(type="conflict"))),
    ("optional not both sides", "optional は", m_file("concepts.yaml", lambda d: d["relationships"][0].update(optional=True))),
    ("transition to unknown state", "states にない", m_file("concepts.yaml", lambda d: d["entities"][2]["transitions"].append({"from": "完了", "to": "出荷済"}))),
    ("number split by YAML comma (warning)", "カンマで分割", m_file("overview.yaml", lambda d: d.update(nfr_highlights=["月に約1", "200件"]))),
    # cross-checks between functions, actions, entities and questions
    ("action effects miss a CRUD write (warning)", "アクション型の effects にない", m_file("ontology.yaml", lambda d: d["action_types"][0].update(effects=[{"raise": "DE-002"}]))),
    ("effect beyond the function's CRUD (warning)", "CRUD にない", m_file("ontology.yaml", lambda d: d["action_types"][0]["effects"].append({"modify": "OT-001"}))),
    ("writing function without action type (warning)", "アクション型がない",
     m_file("ontology.yaml", lambda d: d.update(action_types=[a for a in d["action_types"] if a["function"] != "F-006"]))),
    ("entity no function creates (warning)", "しないエンティティ 3 件", m_file("functions.yaml", lambda d: next(f for f in d if f["id"] == "F-006").update(entities={"E-001": "RU"}))),
    ("object type no question reaches (warning)", "どの質問の経路にも出てこない",
     m_file("cq.yaml", lambda d: [q.update(answerable=False, path=[], reason="x", question_ref="Q-002") for q in d if "OT-001" in (q.get("path") or [])])),
    # evidence and refs
    ("refs with an empty element", "refs: 空の要素がある", m_file("functions.yaml", lambda d: d[0].update(refs=[None]))),
    ("refs with only empty elements", "refs が空", m_file("functions.yaml", lambda d: d[0].update(refs=[None, ""]))),
    ("as_is_refs citing to-be evidence", "将来（to-be）の根拠", m_flow("BF-01-S03", lambda s: s.update(as_is_refs=["EV-001-0003"]))),
    ("removed step citing to-be evidence", "removed_steps.as_is_refs: EV-001-0003", m_file("flows.yaml", lambda d: d[0].update(
        removed_steps=[{"action": "紙で回覧する", "reason": "システムで承認する", "as_is_refs": ["EV-001-0003"]}]))),
    # flow ends and link multiplicity
    ("send-back loop with no way out", "どの終了手順（end: true）にもたどり着けない", m_file("flows.yaml", no_exit_loop)),
    ("flow without an end step", "終了）がない", m_flow("BF-02-S02", lambda s: (s.pop("end"), s.update(next=["BF-02-S01"])))),
    ("link type multiplicity against relationship", "多重度 N:M が関連", m_file("ontology.yaml", lambda d: d["link_types"][0].update(cardinality="N:M"))),
    ("states without transitions (warning)", "transitions がない", m_file("concepts.yaml", lambda d: d["entities"][2].pop("transitions"))),
    # wrong types give one diagnostic each, never a traceback
    ("wrong type: a flow step written as text", "各要素はマッピング", m_file("flows.yaml", lambda d: d[0]["steps"].append("BF-01-S99"))),
    ("wrong type: a term written as a list", "term: 「['受注']」は文字列で書く", m_file("glossary.yaml", lambda d: d[0].update(term=["受注"]))),
    ("wrong type: an effect value written as a list", "の値は ID の文字列で書く",
     m_file("ontology.yaml", lambda d: d["action_types"][0]["effects"].append({"create": ["OT-001"]}))),
    ("wrong type: scope written as a list", "scope: マッピング", m_file("overview.yaml", lambda d: d.update(scope=["受注"]))),
    ("empty model file", "ステージ5のファイルが空", write("flows.yaml", "")),
    # competency questions: answer conditions
    ("CQ answer property off the path", "OT-001 が path にない", m_file("cq.yaml", lambda d: d[0]["answer"].update(properties=["OT-001.品目コード"]))),
    ("CQ answer property unknown", "OT-003 にプロパティ「在庫」がない", m_file("cq.yaml", lambda d: d[0]["answer"].update(properties=["OT-003.在庫"]))),
    ("CQ filter without condition", "{property, condition}", m_file("cq.yaml", lambda d: d[0]["answer"]["filters"][0].pop("condition"))),
    ("CQ without answer (warning)", "answer.properties）がない質問 1 件: CQ-001", m_file("cq.yaml", lambda d: d[0].pop("answer"))),
    # questions: what depends on them
    ("question affects an unknown item", "F-999 が存在しない", m_file("questions.yaml", lambda d: d[3].update(affects=["F-999"]))),
    ("answer not worked into an affected item (warning)", "回答 EV-USER-0001 を引いていない affects の項目 1 件: F-001",
     m_file("questions.yaml", lambda d: d[0]["affects"].append("F-001"))),
    ("assumption without affects (warning)", "affects（その仮定に依存する設計項目）がないもの 1 件: A-003", m_file("questions.yaml", lambda d: d[2].pop("affects"))),
    ("assumed question without recommendation", "Q-002: 必須項目 recommendation", m_file("questions.yaml", lambda d: d[1].update(status="assumed"))),
]

EVIL = '品目"A"#1;[x]{y}<b>%%-->:'


def make_stress(base, dst):
    """Copy of the sample with markup-hostile labels, a context of 31 entities and an ontology of 17 nodes."""
    shutil.copytree(base, dst, ignore=shutil.ignore_patterns("site", "_report.yaml"))
    m = dst / "model"
    g, c, d, o = (ld(m / n) for n in ("glossary.yaml", "concepts.yaml", "domain.yaml", "ontology.yaml"))
    g[1]["term"] = c["entities"][0]["name"] = o["object_types"][0]["name"] = EVIL
    c["relationships"][0]["verb"] = '対象"と"する;#'
    d["contexts"][2]["name"] = '基準[情報]{x}"'
    extra = {"basis": "proposed", "rationale": "負荷試験", "status": "draft"}
    for i in range(100, 130):
        g.append({"id": f"T-{i}", "term": f"部品{i}", "reading": "ぶひん", "definition": f"部品{i}。", **extra})
        c["entities"].append({"id": f"E-{i}", "name": f"部品{i}", "term": f"T-{i}", "kind": "resource", "description": "試験用。",
                              "attributes": [{"name": "コード", "key": True}], **extra})
        c["relationships"].append({"id": f"R-{i}", "from": f"E-{i}", "to": "E-001", "verb": "構成する", "cardinality": "N:1",
                                   "optional": {"from": False, "to": True}, **extra})
        d["contexts"][2]["entities"].append(f"E-{i}")
        if i < 112:
            o["object_types"].append({"id": f"OT-{i}", "name": f"部品{i}", "api_name": f"Part{i}", "entity": f"E-{i}", "title_property": "コード",
                                      "properties": [{"name": "コード", "api_name": "code", "type": "string", "attribute": "コード"}], **extra})
            o["link_types"].append({"id": f"LT-{i}", "name": "構成する", "inverse_name": "構成される", "from": f"OT-{i}", "to": "OT-001",
                                    "cardinality": "N:1", "relationship": f"R-{i}", **extra})
    for n, data in (("glossary.yaml", g), ("concepts.yaml", c), ("domain.yaml", d), ("ontology.yaml", o)):
        dump(m / n, data)


def find_browser():
    cands = [os.environ.get("SUMIDASHI_BROWSER", ""),
             r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
             r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    cands += [shutil.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((c for c in cands if c and Path(c).exists()), None)


def render_dom(browser, page, profile):
    """Open a page from file:// in headless Chromium, let scripts run; return (exit code, DOM, stderr)."""
    try:
        r = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                            "--virtual-time-budget=8000", "--dump-dom", page.resolve().as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "", f"{type(e).__name__}: {e}"
    return r.returncode, r.stdout, r.stderr


SVG_RE = re.compile(r'<svg class="dg [^"]*".*?</svg>', re.S)


def svg_report(html_text):
    """Count the diagrams on a page and check each one is well-formed XML."""
    svgs = SVG_RE.findall(html_text)
    bad = []
    for s in svgs:
        try:
            ET.fromstring(s)
        except ET.ParseError as e:
            bad.append(str(e))
    return len(svgs), bad


def tree_hash(d):
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def temp_dir():
    """A temp folder whose cleanup never fails the run: on Windows a browser helper can hold its profile files for a moment."""
    try:
        return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    except TypeError:   # Python 3.9
        class Lenient(tempfile.TemporaryDirectory):
            def __exit__(self, *exc):
                try:
                    self.cleanup()
                except OSError:
                    pass
        return Lenient()


def site_text(ws):
    """Every page and data.js of a built site, as one string."""
    s = ws / "site"
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(s.glob("*.html"))) + (s / "assets" / "data.js").read_text(encoding="utf-8")


def make_project(base, dst):
    """A project folder: dst/sumidashi (a copy of the sample) plus the source files its index names."""
    ws = dst / "sumidashi"
    shutil.copytree(base, ws, ignore=shutil.ignore_patterns("site", "_report.yaml"))
    for s in ld(ws / "sources" / "index.yaml"):
        if s["path"] != "conversation":
            f = dst / s["path"]
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"{s['id']} の中身\n", encoding="utf-8")
    return ws


def intake_checks(tmp, base):
    code, out = run(CHECK, base, "--final")
    report("intake check passes", code == 0, out)

    w = tmp / "intake"
    shutil.copytree(base, w)
    (w / "evidence" / "S-003.yaml").write_text("[]\n", encoding="utf-8")
    code, out = run(CHECK, w, "--final")
    report("intake: an extracted source with no records is an error", code == 1 and "S-003: extracted なのに根拠の記録が1件もない" in out, out)
    shutil.rmtree(w)

    shutil.copytree(base, w)
    src = ld(w / "sources" / "index.yaml")
    src[0]["id"] = 7
    src[1]["derived_from"] = ["S-001"]
    dump(w / "sources" / "index.yaml", src)
    q = ld(w / "questions.yaml")
    q[0]["evidence"] = [None, {"a": 1}]
    dump(w / "questions.yaml", q)
    code, out = run(CHECK, w)
    report("intake: wrong types give diagnostics, not a traceback",
           code == 1 and "Traceback" not in out and "想定外" not in out and "id: 「7」は文字列で書く" in out and "derived_from" in out, out)
    shutil.rmtree(w)

    shutil.copytree(base, w)
    src = ld(w / "sources" / "index.yaml")
    src[0]["dated"] = dt.date(2026, 10, 1)   # written unquoted, so YAML reads it as a date: still valid
    dump(w / "sources" / "index.yaml", src)
    ev = ld(w / "evidence" / "S-001.yaml")
    ev[0]["locator"] = 12                    # a page number
    dump(w / "evidence" / "S-001.yaml", ev)
    code, out = run(CHECK, w, "--final")
    report("intake: an unquoted date and a numeric locator are accepted", code == 0, out)
    shutil.rmtree(w)

    shutil.copytree(base, w)
    src = ld(w / "sources" / "index.yaml")
    src[1]["sensitivity"] = "restricted"   # S-002; S-003 is derived from it
    dump(w / "sources" / "index.yaml", src)
    code, out = run(CHECK, w, "--final")
    report("intake: a source derived from a restricted one is flagged", code == 0 and "S-003: S-002（restricted）から派生" in out, out)

    proj = tmp / "proj-fp"
    ws = make_project(base, proj)
    code, out = run(CHECK, ws, "--final", "--record")
    fp = ld(ws / "sources" / "_fingerprints.yaml") if (ws / "sources" / "_fingerprints.yaml").exists() else {}
    report("intake --record writes fingerprints of the extracted sources", code == 0 and sorted(fp) == ["S-001", "S-002", "S-003"], out)
    code, out = run(CHECK, ws, "--final")
    report("intake: unchanged sources give no change warning", code == 0 and "変わった" not in out and "見つからない" not in out, out)
    (proj / "docs" / "要件メモ_生産指示.md").write_text("改訂版\n", encoding="utf-8")
    (proj / "legacy" / "ddl" / "production.sql").unlink()
    code, out = run(CHECK, ws, "--final")
    report("intake: changed and missing source files are reported",
           "S-001: 記録した後に資料ファイルが変わった" in out and "S-002: 資料ファイル legacy/ddl/production.sql が見つからない" in out, out)

    # a workspace kept outside the project names the project in profile.yaml's source_root
    proj = tmp / "proj-root"
    make_project(base, proj)
    ws = tmp / "elsewhere" / "sumidashi"
    shutil.copytree(base, ws, ignore=shutil.ignore_patterns("site", "_report.yaml"))
    prof = ld(ws / "profile.yaml")
    prof["source_root"] = "../../proj-root"
    dump(ws / "profile.yaml", prof)
    src = ld(ws / "sources" / "index.yaml")
    src[1].update(path="legacy/ddl/", members=["production.sql"])   # a member relative to the source's folder
    dump(ws / "sources" / "index.yaml", src)
    code, out = run(CHECK, ws, "--final", "--record")
    fp = ld(ws / "sources" / "_fingerprints.yaml") if (ws / "sources" / "_fingerprints.yaml").exists() else {}
    report("intake: source paths start from profile.yaml's source_root", code == 0 and sorted(fp) == ["S-001", "S-002", "S-003"], out)
    code, out = run(BUILD, ws, "--date", "2026-01-01", "--link-sources")
    report("--link-sources follows source_root too", code == 0, out)


def all_reviewed(ws):
    """The user approved every model item."""
    for p in (ws / "model").glob("*.yaml"):
        p.write_text(p.read_text(encoding="utf-8").replace("status: draft", "status: reviewed"), encoding="utf-8")


def correct_evidence(ws, eid):
    p = ws / "evidence" / f"S-{eid.split('-')[1]}.yaml"
    ev = ld(p)
    next(r for r in ev if r["id"] == eid)["statement"] += "（訂正）"
    dump(p, ev)


def rereview_of(ws):
    """The reviewed items the last validate run lists for review again, with what changed: {ID: detail}."""
    ch = ld(ws / "model" / "_report.yaml").get("evidence_changes") or {}
    return {i: (ch.get("rereview_detail") or {}).get(i) for i in ch.get("rereview") or []}


def approval_checks(tmp, base):
    """Each reviewed item is compared with its own approval record, so a notice stays until that item is approved again."""
    w = tmp / "approval"
    shutil.copytree(base, w)
    all_reviewed(w)
    code, out = run(VALIDATE, w, "--stage", 7, "--baseline")
    rec = (ld(w / "model" / "_baseline.yaml").get("items") or {}).get("F-003") or {}
    report("--baseline records each reviewed item, its fields and the evidence it cites",
           code == 0 and "EV-001-0008" in (rec.get("evidence") or {}) and "summary" in (rec.get("fields") or {}), out)
    correct_evidence(w, "EV-001-0008")   # cited by AG-01 and F-003
    want = {"AG-01": {"evidence": ["EV-001-0008"]}, "F-003": {"evidence": ["EV-001-0008"]}}
    code, out = run(VALIDATE, w, "--stage", 7)
    report("a corrected record flags the reviewed items that cite it, with the reason",
           code == 0 and rereview_of(w) == want and "F-003（根拠の訂正 EV-001-0008）" in out, out)
    code, out = run(VALIDATE, w, "--stage", 3, "--baseline")   # a gate that does not load functions.yaml
    out += run(VALIDATE, w, "--stage", 7)[1]
    report("a --baseline at a lower stage keeps the notices", code == 0 and rereview_of(w) == want, out)
    code, out = run(VALIDATE, w, "--stage", 7, "--baseline")
    out += run(VALIDATE, w, "--stage", 7)[1]
    report("a --baseline without --approve keeps the notices",
           code == 0 and "見直し待ちのまま残した項目 2 件: AG-01, F-003" in out and rereview_of(w) == want, out)
    code, out = run(VALIDATE, w, "--stage", 7, "--baseline", "--approve", "F-003")
    out += run(VALIDATE, w, "--stage", 7)[1]
    report("--approve F-003 clears F-003 and leaves AG-01", code == 0 and list(rereview_of(w)) == ["AG-01"], out)

    fn = ld(w / "model" / "functions.yaml")
    f1 = next(f for f in fn if f["id"] == "F-001")
    f1["summary"] = "受注と在庫から、品目ごとの所要量を計算する。"   # wording only: the evidence is unchanged
    dump(w / "model" / "functions.yaml", fn)
    m_flow("BF-02-S01", lambda s: s.update(description="現品票のバーコードからロット番号を読み取る。"))(w / "model")
    code, out = run(VALIDATE, w, "--stage", 7)
    got = rereview_of(w)
    report("an edit of a reviewed item is flagged with the fields and steps that changed",
           code == 0 and got.get("F-001") == {"fields": ["summary"]} and got.get("BF-02") == {"steps": ["BF-02-S01"]}
           and "F-001（変わった項目 summary）" in out and "BF-02（変わった手順 BF-02-S01）" in out, out)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    issues = (w / "site" / "issues.html").read_text(encoding="utf-8")
    report("the site says what changed in each item to review again", code == 0 and "<code>summary</code> が変わった" in issues
           and 'data-id="EV-001-0008">EV-001-0008</a></span> が訂正・削除された' in issues, out)

    before = (w / "model" / "_baseline.yaml").read_text(encoding="utf-8")
    code, out = run(VALIDATE, w, "--stage", 7, "--baseline", "--approve", "F-001,F-999,BF-02-S01")
    code2, out2 = run(VALIDATE, w, "--approve", "F-001")
    report("--approve refuses unknown IDs and steps, and needs --baseline",
           code == 1 and "F-999: 存在しない" in out and "BF-02-S01: 手順はフローごと承認する" in out and code2 == 2
           and before == (w / "model" / "_baseline.yaml").read_text(encoding="utf-8"), out + out2)

    # a baseline written before records per item: compared as before, and its pending changes survive the next --baseline
    old = tmp / "old-baseline"
    shutil.copytree(base, old)
    all_reviewed(old)
    run(VALIDATE, old, "--baseline")
    b = ld(old / "model" / "_baseline.yaml")
    dump(old / "model" / "_baseline.yaml", {k: b[k] for k in ("validator_version", "stage", "evidence")})
    correct_evidence(old, "EV-001-0008")
    code, out = run(VALIDATE, old)
    ok = code == 0 and out.count("古い形式") == 1 and rereview_of(old) == want and "Traceback" not in out
    code, out2 = run(VALIDATE, old, "--baseline")
    out += out2 + run(VALIDATE, old)[1]
    report("an older baseline without item records still works", ok and code == 0 and rereview_of(old) == want
           and "items" in ld(old / "model" / "_baseline.yaml") and out.count("古い形式") == 2, out)


def baseline_checks(tmp, base):
    w = tmp / "baseline"
    shutil.copytree(base, w)
    code, out = run(VALIDATE, w, "--baseline")
    report("validate --baseline records the evidence", code == 0 and (w / "model" / "_baseline.yaml").exists(), out)
    code, out = run(VALIDATE, w)
    report("no evidence change, no change warning", code == 0 and "根拠が変わった" not in out, out)
    ev = ld(w / "evidence" / "S-USER.yaml")
    ev[0]["statement"] += "（工程単位の採番はやめる）"          # EV-USER-0001, cited by E-004, R-004, AG-02 ...
    dump(w / "evidence" / "S-USER.yaml", ev)
    ev1 = ld(w / "evidence" / "S-001.yaml")
    ev1.append(dict(ev1[0], id="EV-001-0099", statement="追加された事実"))
    dump(w / "evidence" / "S-001.yaml", ev1)
    c = ld(w / "model" / "concepts.yaml")
    next(e for e in c["entities"] if e["id"] == "E-004")["status"] = "reviewed"
    dump(w / "model" / "concepts.yaml", c)
    code, out = run(VALIDATE, w)
    report("changed evidence lists the items that cite it and the reviewed ones",
           code == 0 and "追加 1・訂正 1・削除 0 件" in out and "訂正・削除された根拠を引いている項目" in out
           and "根拠が追加された資料（S-001）を引いている項目" in out and "見直しが必要な項目 1 件: E-004" in out, out)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    issues = (w / "site" / "issues.html").read_text(encoding="utf-8")
    report("the site shows what to review again", code == 0 and "承認後に変わって見直す項目" in issues
           and "承認後に根拠や内容が変わった項目" in (w / "site" / "index.html").read_text(encoding="utf-8"), out)
    f = ld(w / "model" / "functions.yaml")
    f[0]["refs"] = ["EV-001-9999"]
    dump(w / "model" / "functions.yaml", f)
    before = (w / "model" / "_baseline.yaml").read_text(encoding="utf-8")
    code, out = run(VALIDATE, w, "--baseline")
    report("--baseline is not recorded while there are errors", code == 1 and before == (w / "model" / "_baseline.yaml").read_text(encoding="utf-8"), out)
    approval_checks(tmp, base)


def build_checks(tmp, base):
    code, out = run(BUILD, base, "--date", "2026-01-01")
    report("build exits 0 (validation and link check clean)", code == 0, out)
    site = base / "site"
    h1 = tree_hash(site)
    run(BUILD, base, "--date", "2026-01-01")
    report("build is deterministic", h1 == tree_hash(site))
    csv = (site / "exports" / "functions.csv").read_bytes()
    report("functions.csv has UTF-8 BOM", csv.startswith(b"\xef\xbb\xbf"))
    onto = (site / "ontology.html").read_text(encoding="utf-8")
    report("competency questions show their answer conditions", "答えになる値" in onto and "絞り込む条件" in onto)
    issues = (site / "issues.html").read_text(encoding="utf-8")
    report("questions show the items that depend on them", "回答しだいで見直す項目" in issues and "仮定して進めている内容" in issues)

    # a model with errors is not built, and the site already there stays as it was
    w = tmp / "broken"
    shutil.copytree(base, w)
    f = ld(w / "model" / "functions.yaml")
    f[0]["refs"] = ["EV-001-9999"]
    dump(w / "model" / "functions.yaml", f)
    code, out = run(BUILD, w, "--date", "2026-01-02")
    report("build refuses a model that fails validation and keeps the old site",
           code == 1 and "EV-001-9999 が存在しない" in out and "ビルドしない" in out and tree_hash(w / "site") == h1, out)

    # states without transitions: listed, never guessed
    w = tmp / "states"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    c = ld(w / "model" / "concepts.yaml")
    c["entities"][2].pop("transitions")
    dump(w / "model" / "concepts.yaml", c)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    dm = (w / "site" / "data-model.html").read_text(encoding="utf-8")
    report("states without transitions draw no guessed arrows", code == 0 and 'data-from="完了" data-to="取消"' not in dm
           and "まだ定義されていない" in dm, out)

    # a model that has only reached stage 4, and --stage on a full model
    w = tmp / "partial"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    for n in ("flows.yaml", "functions.yaml", "ontology.yaml", "cq.yaml"):
        (w / "model" / n).unlink()
    code, out = run(BUILD, w, "--date", "2026-01-01")
    report("a model at stage 4 builds, with later pages marked as not made yet", code == 0 and "stage 4" in out
           and "この資料はまだ作っていない" in (w / "site" / "flows.html").read_text(encoding="utf-8"), out)
    code, out = run(BUILD, base, "--stage", "3", "--date", "2026-01-01")
    report("--stage builds only up to that stage", code == 0 and "stage 3" in out
           and "この資料はまだ作っていない" in (site / "functions.html").read_text(encoding="utf-8"), out)
    run(BUILD, base, "--date", "2026-01-01")

    # --link-sources: paths are relative to the project root, wherever the build runs from
    proj = tmp / "proj-links"
    ws = make_project(base, proj)
    code, out = run(BUILD, ws, "--date", "2026-01-01", "--link-sources", cwd=tmp)
    hrefs = re.findall(r'<a href="([^"#]+)">(?:docs|legacy|sumidashi)/', (ws / "site" / "sources.html").read_text(encoding="utf-8"))
    ok = code == 0 and len(hrefs) == 4 and all((ws / "site" / html.unescape(h)).resolve().is_file() for h in hrefs)
    report("--link-sources links resolve from another working folder", ok, out + "\n" + "\n".join(hrefs))
    h_ok = tree_hash(ws / "site")
    (proj / "docs" / "要件メモ_生産指示.md").unlink()
    code, out = run(BUILD, ws, "--date", "2026-01-01", "--link-sources", cwd=tmp)
    report("a missing source file fails the build and keeps the old site", code == 1 and "資料ファイルがない" in out
           and tree_hash(ws / "site") == h_ok and (ws / "site.new").is_dir(), out)

    # escaping, restricted sources and --share
    evil = tmp / "evil"
    shutil.copytree(base, evil, ignore=shutil.ignore_patterns("site"))
    ev = ld(evil / "evidence" / "S-001.yaml")
    ev[0]["statement"] = '<script>alert(1)</script></script>"\''
    dump(evil / "evidence" / "S-001.yaml", ev)
    code, out = run(BUILD, evil, "--date", "2026-01-01")
    html_ok = "<script>alert(1)" not in (evil / "site" / "sources.html").read_text(encoding="utf-8")
    js_ok = "</script>" not in (evil / "site" / "assets" / "data.js").read_text(encoding="utf-8")
    report("source text is escaped in HTML and data.js", code == 0 and html_ok and js_ok, out)

    src = ld(evil / "sources" / "index.yaml")
    src[0]["sensitivity"] = "restricted"   # S-001
    src[1]["sensitivity"] = "restricted"   # S-002, so S-003 (derived from it) is restricted too
    dump(evil / "sources" / "index.yaml", src)
    ev[0]["quote"] = "社外秘の引用"
    dump(evil / "evidence" / "S-001.yaml", ev)
    ev3 = ld(evil / "evidence" / "S-003.yaml")
    ev3[0]["quote"] = "派生資料の逐語"
    dump(evil / "evidence" / "S-003.yaml", ev3)
    run(BUILD, evil, "--date", "2026-01-01")
    text = site_text(evil)
    report("restricted quotes are withheld, also from derived sources", "社外秘の引用" not in text and "派生資料の逐語" not in text)

    ev1 = ld(evil / "evidence" / "S-001.yaml")
    secrets = [r["statement"] for r in ev1] + ["docs/要件メモ_生産指示.md", "生産管理課がまとめた新システムへの要望"]
    ev_user = ld(evil / "evidence" / "S-USER.yaml")
    ev_user[0]["quote"] = "共有では伏せる引用"
    dump(evil / "evidence" / "S-USER.yaml", ev_user)
    code, out = run(BUILD, evil, "--date", "2026-01-01", "--share")
    text = site_text(evil)
    leaked = [s for s in secrets if s in text]
    report("--share leaves only the IDs of restricted sources", code == 0 and not leaked and "EV-001-0001" in text
           and "共有では伏せる引用" not in text and "共有用" in text, out + f"\nleaked: {leaked[:3]}")
    code, out = run(BUILD, evil, "--share", "--link-sources")
    report("--share with --link-sources is refused", code == 2 and "同時に使えない" in out, out)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    with temp_dir() as tmp:
        tmp = Path(tmp)
        base = tmp / "base"
        shutil.copytree(SAMPLE, base, ignore=shutil.ignore_patterns("site", "_report.yaml", "_baseline.yaml", "_fingerprints.yaml"))

        intake_checks(tmp, base)
        for st in range(1, 8):
            code, out = run(VALIDATE, base, "--stage", st, "--quiet")
            report(f"validate stage {st} passes", code == 0, out)

        for name, expect, apply in MUTATIONS:
            work = tmp / "mut"
            if work.exists():
                shutil.rmtree(work)
            shutil.copytree(base, work)
            apply(work / "model")
            code, out = run(VALIDATE, work)
            crashed = "Traceback" in out or "想定外の入力" in out
            if expect.startswith("!"):
                report(f"mutation: {name}", expect[1:] not in out and not crashed, out)
            else:
                report(f"mutation: {name}", expect in out and not crashed, out)

        baseline_checks(tmp, base)
        build_checks(tmp, base)

        # ---- diagrams: drawn at build time as SVG; every one must be well-formed ----
        stress = tmp / "stress"
        make_stress(base, stress)
        code, out = run(BUILD, stress, "--date", "2026-01-01")
        report("stress build exits 0 (hostile labels, 31-entity context, 17-node ontology)", code == 0, out)
        model = {n: ld(base / "model" / f"{n}.yaml") for n in ("flows", "concepts", "domain")}
        n_flows = len(model["flows"])
        n_ctx = len(model["domain"]["contexts"])
        n_states = sum(1 for e in model["concepts"]["entities"] if e.get("states") and e.get("transitions"))
        expect = [  # (workspace, page, {diagram class: count}, notices about skipped diagrams)
            (base, "index.html", {"dg-context": 1}, 0),
            (base, "flows.html", {"dg-swim": n_flows}, 0),
            (base, "data-model.html", {"dg-er": 1 + n_ctx, "dg-states": n_states, "dg-legend": 1 + n_ctx}, 0),
            (base, "domain-model.html", {"dg-cmap": 1, "dg-storm": 1}, 0),
            (base, "ontology.html", {"dg-onto": 1}, 0),
            (base, "traceability.html", {"dg-trace": 1}, 0),
            (stress, "data-model.html", {"dg-er": n_ctx}, 1),     # the 31-entity context gets a notice instead
            (stress, "ontology.html", {"dg-onto": 1}, 0),
            (stress, "domain-model.html", {"dg-cmap": 1}, 0),
        ]
        for ws, page, kinds, notices in expect:
            text = (ws / "site" / page).read_text(encoding="utf-8")
            n, bad = svg_report(text)
            got = {k: len(re.findall(rf'<svg class="dg [^"]*\b{k}\b', text)) for k in kinds}
            n_notice = text.count('<p class="notice">エンティティが25を超える')
            ok = got == kinds and not bad and n_notice == notices
            report(f"diagrams on [{ws.name}] {page}: {got}", ok, f"expected {kinds}, notices {n_notice}/{notices}, xml errors {bad[:3]}")
        swim = (base / "site" / "flows.html").read_text(encoding="utf-8")
        report("swimlane draws a loop back for the send-back branch", 'class="dg-edge back"' in swim)

        # ---- behaviour in a real browser from file:// (optional) ----
        browser = find_browser()
        if not browser:
            print("SKIP browser checks: no Chrome/Edge/Chromium found (set SUMIDASHI_BROWSER)")
        else:
            profile = tmp / "browser-profile"
            probe = tmp / "probe.html"
            probe.write_text('<!DOCTYPE html><html><body><p id="probe">ok</p></body></html>', encoding="utf-8")
            rc, dom, err = render_dom(browser, probe, profile)
            if 'id="probe"' not in dom:
                # the browser itself does not run here (sandbox, permissions, policy): not a failure of the pages
                print(f"SKIP browser checks: {browser} returned no page even for a blank test page (exit code {rc}).")
                print("     stderr: " + (" / ".join(err.strip().splitlines()[-5:]) or "(empty)"))
                browser = None
        if browser:
            for ws, page in ((base, "index.html"), (base, "flows.html"), (base, "data-model.html"), (base, "traceability.html"),
                             (stress, "ontology.html"), (stress, "glossary.html")):
                rc, dom, err = render_dom(browser, ws / "site" / page, profile)
                frames = dom.count('class="dg-frame')
                zooms = dom.count('class="dg-zoom"')
                ok = 'data-ready="1"' in dom and 'data-error' not in dom and zooms == frames
                detail = f"browser {browser}\nexit code {rc}\nstderr (last lines):\n" + "\n".join(err.strip().splitlines()[-8:]) + f"\nDOM: {dom[:300]}"
                report(f"scripts run from file:// [{ws.name}] {page} (diagram viewers {zooms}/{frames})", ok, detail)

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
