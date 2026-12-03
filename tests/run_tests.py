#!/usr/bin/env python3
"""End-to-end and regression tests for the blueprint skills.

Usage: python tests/run_tests.py
Runs against tests/sample-project/blueprint (never modified; mutations use a temp copy):
  1. check_intake.py --final passes
  2. validate.py passes at every stage 1-7
  3. each mutation below makes validate.py report the expected message
  4. build.py exits 0, is byte-deterministic, writes a BOM CSV and escapes HTML
"""
import hashlib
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
SAMPLE = ROOT / "tests" / "sample-project" / "blueprint"
CHECK = ROOT / "blueprint-intake" / "scripts" / "check_intake.py"
VALIDATE = ROOT / "blueprint-modeling" / "scripts" / "validate.py"
BUILD = ROOT / "blueprint-publish" / "scripts" / "build.py"
results = []


def run(*args):
    r = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stdout + r.stderr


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
    cands = [os.environ.get("BLUEPRINT_BROWSER", ""),
             r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
             r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    cands += [shutil.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((c for c in cands if c and Path(c).exists()), None)


def render_dom(browser, page, profile):
    """Open a page from file:// in headless Chromium, let scripts run, return the resulting DOM."""
    r = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                        "--virtual-time-budget=8000", "--dump-dom", page.resolve().as_uri()],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    return r.stdout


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


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        base = tmp / "base"
        shutil.copytree(SAMPLE, base, ignore=shutil.ignore_patterns("site", "_report.yaml"))

        code, out = run(CHECK, base, "--final")
        report("intake check passes", code == 0, out)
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
            if expect.startswith("!"):
                report(f"mutation: {name}", expect[1:] not in out, out)
            else:
                report(f"mutation: {name}", expect in out, out)

        code, out = run(BUILD, base, "--date", "2026-01-01")
        report("build exits 0 (link check clean)", code == 0, out)
        site = base / "site"
        h1 = tree_hash(site)
        run(BUILD, base, "--date", "2026-01-01")
        report("build is deterministic", h1 == tree_hash(site))
        csv = (site / "exports" / "functions.csv").read_bytes()
        report("functions.csv has UTF-8 BOM", csv.startswith(b"\xef\xbb\xbf"))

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
        src[0]["sensitivity"] = "restricted"
        dump(evil / "sources" / "index.yaml", src)
        ev[0]["quote"] = "社外秘の引用"
        dump(evil / "evidence" / "S-001.yaml", ev)
        run(BUILD, evil, "--date", "2026-01-01")
        report("restricted quotes are withheld", "社外秘の引用" not in (evil / "site" / "sources.html").read_text(encoding="utf-8")
               and "社外秘の引用" not in (evil / "site" / "assets" / "data.js").read_text(encoding="utf-8"))

        # ---- diagrams: drawn at build time as SVG; every one must be well-formed ----
        stress = tmp / "stress"
        make_stress(base, stress)
        code, out = run(BUILD, stress, "--date", "2026-01-01")
        report("stress build exits 0 (hostile labels, 31-entity context, 17-node ontology)", code == 0, out)
        model = {n: ld(base / "model" / f"{n}.yaml") for n in ("flows", "concepts", "domain")}
        n_flows = len(model["flows"])
        n_ctx = len(model["domain"]["contexts"])
        n_states = sum(1 for e in model["concepts"]["entities"] if e.get("states"))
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
            print("SKIP browser checks: no Chrome/Edge/Chromium found (set BLUEPRINT_BROWSER)")
        else:
            profile = tmp / "browser-profile"
            for ws, page in ((base, "index.html"), (base, "flows.html"), (base, "data-model.html"), (base, "traceability.html"),
                             (stress, "ontology.html"), (stress, "glossary.html")):
                dom = render_dom(browser, ws / "site" / page, profile)
                frames = dom.count('class="dg-frame')
                zooms = dom.count('class="dg-zoom"')
                ok = 'data-ready="1"' in dom and 'data-error' not in dom and zooms == frames
                report(f"scripts run from file:// [{ws.name}] {page} (diagram viewers {zooms}/{frames})", ok, dom[:300])

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
