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
import zipfile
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
        p = m / name if (m / name).exists() else m.parent / name   # like m_file: model/, else the workspace
        p.write_text(text, encoding="utf-8")
    return apply


MUTATIONS = [
    # the build renders what the validator loaded: booleans, duplicate keys, the optional files, evidence values
    ("boolean written as a string", "R-001: relationships.optional.from: 「false」は true か false で書く",
     m_file("concepts.yaml", lambda d: d["relationships"][0]["optional"].update({"from": "false"}))),
    ("key written twice", "profile.yaml: -: キー「style」が重複している（3 行目）",
     write("profile.yaml", "system_name: 生産指示システム\nstyle: dearu\nstyle: desumasu\n")),
    ("narrative written as a list", "model/narrative.yaml: -: ファイル全体: マッピング", write("narrative.yaml", "- just a list\n")),
    ("narrative pages written as text", "model/narrative.yaml: -: pages: マッピング", write("narrative.yaml", "pages: ok\n")),
    ("profile written as a list", "profile.yaml: -: ファイル全体: マッピング", write("profile.yaml", "- x\n")),
    ("profile style written as a list", "profile.yaml: -: style: 「[1]」は文字列で書く", m_file("profile.yaml", lambda d: d.update(style=[1]))),
    ("profile style outside its enum", "style: 「keigo」は dearu | desumasu", m_file("profile.yaml", lambda d: d.update(style="keigo"))),
    ("evidence confidence outside its enum", "EV-001-0001: confidence: 「maybe」は grounded | inferred",
     m_file("evidence/S-001.yaml", lambda d: d[0].update(confidence="maybe"))),
    ("evidence kind outside its enum", "EV-001-0001: kind: 「rumour」は", m_file("evidence/S-001.yaml", lambda d: d[0].update(kind="rumour"))),
    ("evidence tense outside its enum", "EV-001-0001: tense: 「someday」は", m_file("evidence/S-001.yaml", lambda d: d[0].update(tense="someday"))),
    ("misspelled tense of evidence cited as current", "EV-001-0003: tense: 「tobe」は", both(
        m_file("evidence/S-001.yaml", lambda d: d[2].update(tense="tobe")),
        m_flow("BF-01-S03", lambda s: s.update(as_is_refs=["EV-001-0003"])))),
    ("evidence without locator", "EV-002-0001: 必須項目 locator がない", m_file("evidence/S-002.yaml", lambda d: d[0].pop("locator"))),
    ("grounded item on inferred evidence only (warning)", "根拠がすべて推定（confidence: inferred）の項目 1 件: T-009",
     m_file("glossary.yaml", lambda d: next(t for t in d if t["id"] == "T-009").update(basis="grounded"))),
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
    ("entity no function creates (warning)", "しないエンティティ 2 件: E-001 品目、E-002 受注", m_file("functions.yaml", lambda d: next(f for f in d if f["id"] == "F-006").update(entities={"E-001": "RU"}))),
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
    # competency questions as acceptance tests: CQ-012 sums the stock that can be allocated as of a time
    ("CQ on values the model lacks is unanswerable, one line per question", "CQ-012 に答えられない: OT-005 にプロパティ「品質区分」「引当状態」がない",
     m_file("ontology.yaml", lambda d: next(o for o in d["object_types"] if o["id"] == "OT-005").update(properties=[
         p for p in next(o for o in d["object_types"] if o["id"] == "OT-005")["properties"] if p["name"] not in ("品質区分", "引当状態")]))),
    ("CQ case with a property the model lacks", "CQ-012 に答えられない: OT-005 にプロパティ「ロット番号」がない",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0]["given"][0]["values"].update(ロット番号="L-1"))),
    ("CQ case expecting another answer", "期待値 100、与えたデータからは 80",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0].update(expected=100))),
    ("CQ case asked before the allocation", "期待値 80、与えたデータからは 100",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0].update(at="2026-03-31T12:00"))),
    ("CQ filter value outside the enum", "answer.filters「OT-005.品質区分」.values: 「合格品」は「品質区分」の values（良品 | 品質保留 | 不良）にない",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["answer"]["filters"][0].update(values=["合格品"]))),
    ("CQ at on a property that is no date", "answer.at: 「OT-005.数量」は date か datetime のプロパティにする（いまは number）",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["answer"].update(at="OT-005.数量"))),
    ("CQ sum of a property that is no number", "sum のときは answer.properties に number のプロパティを1つだけ書く（「OT-005.品質区分」は enum）",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["answer"].update(properties=["OT-005.品質区分"]))),
    ("CQ case without at when the answer has one", "answer.at があるので at（どの時点で問うか）を書く",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0].pop("at"))),
    ("CQ case value of the wrong type", "given の 2 件目（OT-005）の「数量」: 「40個」は数値で書く",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0]["given"][1]["values"].update(数量="40個"))),
    ("CQ case leaves out a condition's property (warning)", "条件に使うプロパティを書いていないオブジェクトがある（その条件を確かめられない）: 2 件目に「品質区分」",
     m_file("cq.yaml", lambda d: next(q for q in d if q["id"] == "CQ-012")["cases"][0]["given"][1]["values"].pop("品質区分"))),
    # questions: what depends on them
    ("question affects an unknown item", "F-999 が存在しない", m_file("questions.yaml", lambda d: d[3].update(affects=["F-999"]))),
    ("answer not worked into an affected item (warning)", "回答 EV-USER-0001 を引いていない affects の項目 1 件: F-001",
     m_file("questions.yaml", lambda d: d[0]["affects"].append("F-001"))),
    ("assumption without affects (warning)", "affects（その仮定に依存する設計項目）がないもの 1 件: A-003", m_file("questions.yaml", lambda d: d[2].pop("affects"))),
    ("assumed question without recommendation", "Q-002: 必須項目 recommendation", m_file("questions.yaml", lambda d: d[1].update(status="assumed"))),
    # terminal states and undefined dead ends
    ("terminal state not in states", "terminal「消滅」が states にない", m_file("concepts.yaml", lambda d: d["entities"][2].update(terminal=["完了", "消滅"]))),
    ("terminal state with an outgoing transition", "terminal「着手」から出る transitions がある", m_file("concepts.yaml", lambda d: d["entities"][2]["terminal"].append("着手"))),
    ("undeclared dead-end state (warning)", "遷移先が未定義の状態: 着手（終端なら terminal に書く）",
     m_file("concepts.yaml", lambda d: d["entities"][2].update(transitions=[t for t in d["entities"][2]["transitions"] if t["from"] != "着手"]))),
    ("state in no transition (warning)", "どの遷移にも現れない状態: 着手", m_file("concepts.yaml", lambda d: d["entities"][2].update(
        transitions=[t for t in d["entities"][2]["transitions"] if "着手" not in (t["from"], t["to"])]))),
    # event consumers and policy when must describe the same wiring
    ("policy when differs from the event consumers", "consumers の PL-01 は when が DE-003 で", m_file("domain.yaml", lambda d: next(
        p for p in d["policies"] if p["id"] == "PL-01").update(when="DE-003"))),
    ("event consumers miss a policy", "ポリシー PL-02 の when がこのイベントなのに consumers にない", m_file("domain.yaml", lambda d: next(
        e for e in d["events"] if e["id"] == "DE-003").update(consumers=["BC-01"]))),
    # business rules: one ID for the judgement that invariants, flow branches, functions and action types apply
    ("flow path that breaks a rule", "BF-03-S03: 分岐「着手済み」（E-003 が 着手）から BF-03-S04 で 取消 に遷移する。"
     "BR-001（着手済みの製造指図は取り消せない。）に反する", m_flow("BF-03-S05", lambda s: s.update(next=["BF-03-S04"]))),
    ("flow path to a transition the entity lacks", "BF-03-S03: 分岐「未着手」（E-003 が 発行済）から BF-03-S04 で 取消 に遷移するが、"
     "E-003 の transitions に 発行済→取消 がない", m_file("concepts.yaml", lambda d: d["entities"][2].update(
         transitions=[t for t in d["entities"][2]["transitions"] if (t["from"], t["to"]) != ("発行済", "取消")]))),
    ("state model allows what a rule forbids", "BR-001: 禁じている 着手→取消 が E-003 の transitions にある",
     m_file("concepts.yaml", lambda d: d["entities"][2]["transitions"].append({"from": "着手", "to": "取消", "by": "F-009"}))),
    ("rule forbids a state the entity lacks", "BR-001: forbids の「中止」が E-003 の states にない",
     m_file("domain.yaml", lambda d: d["rules"][0]["forbids"][0].update(to="中止"))),
    ("rule without statement", "BR-001: 必須項目 statement がない", m_file("domain.yaml", lambda d: d["rules"][0].pop("statement"))),
    ("rule forbids without entity", "BR-001: forbids を書くなら entity", m_file("domain.yaml", lambda d: d["rules"][0].pop("entity"))),
    ("unknown rule in function rules", "F-009: rules: BR-099 が存在しない",
     m_file("functions.yaml", lambda d: next(f for f in d if f["id"] == "F-009").update(rules=["BR-099"]))),
    ("unknown rule in action preconditions", "AT-005: preconditions: BR-099 が存在しない",
     m_file("ontology.yaml", lambda d: next(a for a in d["action_types"] if a["id"] == "AT-005").update(preconditions=["BR-099"]))),
    ("unknown rule in an invariant", "AG-01: invariants.rule: BR-099 が存在しない",
     m_file("domain.yaml", lambda d: d["aggregates"][0]["invariants"][-1].update(rule="BR-099"))),
    ("unknown rule on a branch", "BF-03-S03: next.rule: BR-099 が存在しない", m_flow("BF-03-S03", lambda s: s["next"][1].update(rule="BR-099"))),
    ("branch state not in the entity's states", "BF-03-S03: 分岐「未着手」の state.in「着工前」が E-003 の states にない",
     m_flow("BF-03-S03", lambda s: s["next"][0]["state"].update({"in": ["着工前"]}))),
    ("step transition to a state the entity lacks", "BF-03-S04: transition.to「中止」が E-003 の states にない",
     m_flow("BF-03-S04", lambda s: s["transition"].update(to="中止"))),
    ("step transition of an entity it does not write", "BF-03-S04: transition の E-003 が writes にない", m_flow("BF-03-S04", lambda s: s.pop("writes"))),
    ("branch state on an entity the step does not read (warning)", "BF-03-S03: 分岐が E-003 の状態で分かれるのに、この手順の reads に E-003 がない",
     m_flow("BF-03-S03", lambda s: s.pop("reads"))),
    ("rule nothing applies (warning)", "BR-002: どこにも適用されていないルール", m_file("domain.yaml", lambda d: d["rules"].append(
        {"id": "BR-002", "statement": "承認前の製造指図は現場に出さない。", "basis": "grounded", "refs": ["EV-001-0009"], "status": "draft"}))),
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


def site_text(ws, folder="site"):
    """Every page and data.js of a built site, as one string."""
    s = ws / folder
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


FIXTURES = ROOT / "tests" / "fixtures"
EXTRACT = ROOT / "sumidashi-intake" / "scripts" / "extract.py"


def make_xlsx(path, variant=0):
    """A small .xlsm written with zipfile: sheets 製造 / 品目 / 内部 (hidden), shared strings, a header row, a merged
    range, a formula with a cached value, a defined name, a drawing part and a macro part. variant 1 changes 製造!B5."""
    strings = ["製造指図一覧", "指図番号", "品目コード", "数量", "倍数", "A-1", "A-2", "A-3", "品目名", "ボルト", "ナット", "メモ", "秘密の計算"]
    idx = {s: i for i, s in enumerate(strings)}

    def s(ref, text):
        return f'<c r="{ref}" t="s"><v>{idx[text]}</v></c>'

    def n(ref, v, f=None):
        return f'<c r="{ref}"><f>{f}</f><v>{v}</v></c>' if f else f'<c r="{ref}"><v>{v}</v></c>'

    def sheet(rows, extra=""):
        body = "".join(f'<row r="{r}">{"".join(cs)}</row>' for r, cs in rows)
        return ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheetData>{body}</sheetData>{extra}</worksheet>')

    b5 = "A-3" if variant else "A-2"
    seizo = sheet([
        (1, [s("A1", "製造指図一覧")]),
        (3, [s("A3", "指図番号"), s("B3", "品目コード"), s("C3", "数量"), s("D3", "倍数")]),
        (4, [n("A4", 1001), s("B4", "A-1"), n("C4", 10), n("D4", 20, "C4*2")]),
        (5, [n("A5", 1002), s("B5", b5), n("C5", 5), n("D5", 10, "C5*2")]),
        (6, [n("A6", 1003), s("B6", "A-1"), n("C6", 7), n("D6", 14, "C6*2")]),
    ], '<mergeCells count="1"><mergeCell ref="A1:D1"/></mergeCells><drawing r:id="rId1"/>')
    hinmoku = sheet([
        (1, [s("A1", "品目コード"), s("B1", "品目名")]),
        (2, [s("A2", "A-1"), s("B2", "ボルト")]),
        (3, [s("A3", "A-2"), s("B3", "ナット")]),
    ])
    naibu = sheet([(1, [s("A1", "メモ"), s("B1", "秘密の計算")]), (2, [n("A2", 1), n("B2", 2)])])
    sst = ('<?xml version="1.0" encoding="UTF-8"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           + "".join(f"<si><t>{x}</t></si>" for x in strings) + "</sst>")
    wb = ('<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
          '<sheet name="製造" sheetId="1" r:id="rId1"/><sheet name="品目" sheetId="2" r:id="rId2"/>'
          '<sheet name="内部" sheetId="3" state="hidden" r:id="rId3"/></sheets>'
          '<definedNames><definedName name="製造範囲">製造!$A$3:$D$6</definedName></definedNames></workbook>')
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    def rels(items):
        return ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(f'<Relationship Id="{i}" Type="{rel}/{t}" Target="{tg}"/>' for i, t, tg in items) + "</Relationships>")

    drawing = ('<?xml version="1.0" encoding="UTF-8"?><xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing">'
               '<xdr:twoCellAnchor><xdr:pic/></xdr:twoCellAnchor></xdr:wsDr>')
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": wb,
        "xl/_rels/workbook.xml.rels": rels([("rId1", "worksheet", "worksheets/sheet1.xml"), ("rId2", "worksheet", "worksheets/sheet2.xml"),
                                            ("rId3", "worksheet", "worksheets/sheet3.xml")]),
        "xl/sharedStrings.xml": sst,
        "xl/worksheets/sheet1.xml": seizo, "xl/worksheets/sheet2.xml": hinmoku, "xl/worksheets/sheet3.xml": naibu,
        "xl/worksheets/_rels/sheet1.xml.rels": rels([("rId1", "drawing", "../drawings/drawing1.xml")]),
        "xl/drawings/drawing1.xml": drawing,
        "xl/vbaProject.bin": "binary",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def extract_checks(tmp, base):
    proj = tmp / "extract-proj"
    ws = proj / "sumidashi"
    for sub in ("legacy", "sumidashi/sources", "sumidashi/evidence"):
        (proj / sub).mkdir(parents=True)
    shutil.copy(FIXTURES / "production.sql", proj / "legacy" / "production.sql")
    make_xlsx(proj / "legacy" / "生産管理.xlsm")
    (proj / "legacy" / "old.xls").write_bytes(b"\xd0\xcf\x11\xe0")
    src = [dict(id="S-010", path="legacy/production.sql", kind="schema", tense="as-is", authority="high", dated="2026-01",
                summary="DDL", status="extracted"),
           dict(id="S-011", path="legacy/生産管理.xlsm", kind="spreadsheet", tense="as-is", authority="medium",
                summary="Excel", status="extracted"),
           dict(id="S-012", path="legacy/old.xls", kind="spreadsheet", tense="as-is", authority="low",
                summary="旧Excel", status="extracted")]
    dump(ws / "sources" / "index.yaml", src)

    def ev(sid, n, loc):
        return dict(id=f"EV-{sid[2:]}-{n:04d}", source=sid, locator=loc, kind="entity", statement="x", tense="as-is", confidence="grounded")
    dump(ws / "evidence" / "S-010.yaml", [ev("S-010", 1, "production.sql:13"), ev("S-010", 2, "production.sql:5"),
                                          ev("S-010", 3, "production.sql:23"), ev("S-010", 4, "production.sql:47")])
    dump(ws / "evidence" / "S-011.yaml", [ev("S-011", 1, "シート『製造』!B5"), ev("S-011", 2, "シート『品目』!A2")])
    dump(ws / "evidence" / "S-012.yaml", [ev("S-012", 1, "シート1!A1")])

    code, out = run(EXTRACT, ws)
    report("extract: runs; a .xls source is reported as not supported", code == 0 and "S-012: 未対応の形式（.xls）" in out, out)
    d = ws / "sources" / "derived"
    x = ld(d / "S-010" / "extract.yaml")
    it = {i["key"]: i for i in x["items"]}
    ok = (x["source"] == "S-010" and x["file"] == "legacy/production.sql" and x["dated"] == "2026-01" and x["format"] == "ddl"
          and len(x["sha256"]) == 64 and x["extractor"].startswith("extract.py ")
          and it["table/production_order"]["locator"] == "production.sql:10-19" and it["table/production_order"]["comment"] == "製造指図"
          and it["table/item"]["schema"] == "public")
    report("extract ddl: tables with locator and comment", ok, str(it.get("table/production_order")))
    c = it["column/production_order.status"]
    report("extract ddl: column type, nullable, default, inline comment, line",
           (c["type"], c["nullable"], c["default"], c["comment"], c["locator"]) == ("varchar(10)", False, "'発行済'", "状態区分", "production.sql:13")
           and it["column/item.unit_price"]["type"] == "numeric(10,2)" and it["column/production_order.qty"]["nullable"] is True
           and it["column/production_order.created_at"]["type"] == "timestamp with time zone", str(c))
    pk, fk = it["primary_key/production_order"], it["foreign_key/production_order.fk_item"]
    report("extract ddl: table-level primary key and foreign key", pk["columns"] == ["order_no"] and pk["locator"] == "production.sql:16"
           and fk["columns"] == ["item_code"] and fk["references"] == {"table": "item", "columns": ["item_code"]}
           and fk["on_delete"] == "CASCADE" and it["column/item.item_code"]["nullable"] is False and it["primary_key/item"]["columns"] == ["item_code"], str(fk))
    afk = it["foreign_key/lot.fk_lot_order"]
    report("extract ddl: ALTER TABLE keys, COMMENT ON, CREATE INDEX, inline REFERENCES",
           it["primary_key/lot"]["columns"] == ["lot_no"] and afk["references"]["table"] == "production_order" and afk["locator"] == "production.sql:26"
           and it["table/lot"]["comment"] == "ロット" and it["column/lot.order_no"]["comment"] == "製造指図番号"
           and it["index/item.ux_item_name"]["unique"] is True and it["foreign_key/stock.item_code"]["references"]["table"] == "item", str(afk))
    unp = {u["locator"]: u["reason"] for u in x["unprocessed"]}
    report("extract ddl: procedure and view go to unprocessed with their line range; parsing goes on after it",
           "CREATE PROCEDURE sp_close_order" in unp.get("production.sql:34-40", "") and "CREATE VIEW" in unp.get("production.sql:31", "")
           and "INSERT" in unp.get("production.sql:43-44", "") and "table/stock" in it, str(unp))
    report("extract ddl: a semicolon inside a string or a comment does not split a statement",
           it["column/item.note"]["default"] == "'a;b'" and it["table/item"]["locator"] == "production.sql:3-8")

    y = ld(d / "S-011" / "extract.yaml")
    it = {i["key"]: i for i in y["items"]}
    sheets = [i["name"] for i in y["items"] if i["key"].startswith("sheet/")]
    report("extract xlsx: sheets in order, hidden flagged, used range and formula count",
           y["format"] == "spreadsheet" and sheets == ["製造", "品目", "内部"] and it["sheet/内部"]["hidden"] is True and it["sheet/製造"]["hidden"] is False
           and it["sheet/製造"]["used_range"] == "A1:D6" and it["sheet/製造"]["formula_cells"] == 3, str(it.get("sheet/製造")))
    h = it["header/製造/3"]
    report("extract xlsx: header cells with address and text, data block, merged range, defined name",
           h["locator"] == "シート『製造』!A3:D3" and h["cells"][1] == {"address": "B3", "text": "品目コード"}
           and it["data/製造/3"]["locator"] == "シート『製造』!A4:D6" and it["data/製造/3"]["rows"] == 3
           and it["merged/製造/A1:D1"]["locator"] == "シート『製造』!A1:D1" and "header/品目/1" in it
           and it["defined_name/製造範囲"]["locator"] == "シート『製造』!A3:D6" and "header/製造/1" not in it, str(h))
    tsv = (d / "S-011" / "製造.tsv").read_text(encoding="utf-8").split("\n")
    report("extract xlsx: TSV has column letters, row numbers and cached values",
           tsv[0] == "\tA\tB\tC\tD" and tsv[1] == "1\t製造指図一覧\t\t\t" and tsv[3] == "4\t1001\tA-1\t10\t20" and (d / "S-011" / "内部.tsv").exists(), str(tsv[:5]))
    unp = " / ".join(f"{u['locator']} {u['reason']}" for u in y["unprocessed"])
    report("extract xlsx: drawings and macros are unprocessed", "シート『製造』 図形" in unp and "画像1" in unp and "vbaProject.bin マクロ" in unp, unp)
    report("extract: an unsupported source writes nothing", not (d / "S-012").exists())

    before = tree_hash(d)
    code, out = run(EXTRACT, ws)
    report("extract: a second run changes nothing and says so", code == 0 and before == tree_hash(d) and out.count("変更なし") == 2, out)
    fresh = tmp / "extract-proj2"
    shutil.copytree(proj, fresh)
    run(EXTRACT, fresh / "sumidashi")
    report("extract: output is identical for the same input in another folder",
           (fresh / "sumidashi" / "sources" / "derived" / "S-010" / "extract.yaml").read_bytes() == (d / "S-010" / "extract.yaml").read_bytes()
           and (fresh / "sumidashi" / "sources" / "derived" / "S-011" / "製造.tsv").read_bytes() == (d / "S-011" / "製造.tsv").read_bytes())

    # a source that changed: check_intake hints at extract.py, extract.py says what to read again
    run(CHECK, ws, "--record")
    sql = (proj / "legacy" / "production.sql").read_text(encoding="utf-8")
    sql = sql.replace("status      varchar(10)", "status      varchar(20)")
    sql = sql[:sql.index("CREATE TABLE stock")]    # drop the table at the end
    with open(proj / "legacy" / "production.sql", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(sql)
    make_xlsx(proj / "legacy" / "生産管理.xlsm", variant=1)
    code, out = run(CHECK, ws)
    report("intake: a changed source with an extract points to extract.py",
           "S-010: 記録した後に資料ファイルが変わった" in out and "extract.py S-010 を再実行" in out, out)
    code, out = run(EXTRACT, ws, "S-010", "S-011")
    ch = ld(d / "S-010" / "changes.yaml")
    keys = lambda k: [e["key"] for e in ch[k]]
    report("extract: changes.yaml lists added/removed/changed keys with locators",
           ch["old_sha256"] == x["sha256"] and ch["new_sha256"] == ld(d / "S-010" / "extract.yaml")["sha256"]
           and keys("changed") == ["column/production_order.status"] and ch["changed"][0]["old_locator"] == "production.sql:13"
           and ch["changed"][0]["fields"] == ["type"] and "table/stock" in keys("removed") and "column/stock.qty" in keys("removed")
           and ch["added"] == [] and ch["moved"] == [], str(ch))
    ids = [r["id"] for r in ch["reread_evidence"]]
    report("extract: evidence inside a changed or removed item is listed to read again, the others are not",
           ids == ["EV-010-0001", "EV-010-0004"] and "読み直す根拠 2 件" in out and "EV-010-0001（production.sql:13）" in out
           and "EV-010-0002" not in out and "EV-010-0003" not in out, out)
    cx = ld(d / "S-011" / "changes.yaml")
    report("extract xlsx: a changed cell shows up with its address and the evidence on it is listed",
           cx["cell_changes"] == ["シート『製造』!B5"] and [r["id"] for r in cx["reread_evidence"]] == ["EV-011-0001"]
           and "EV-011-0002" not in out and "シート『製造』!B5" in out, str(cx))
    report("extract ddl: the extract is rewritten after a change", "stock" not in (d / "S-010" / "extract.yaml").read_text(encoding="utf-8"))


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


def loading_checks(tmp, base):
    w = tmp / "loading"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    ev = w / "evidence" / "S-002.yaml"
    ev_text = ev.read_text(encoding="utf-8")
    lines = ev_text.splitlines(keepends=True)
    lines[1] = lines[1].replace("kind: entity,", "kind: entity, kind: rule,", 1)   # EV-002-0002, line 2
    ev.write_text("".join(lines), encoding="utf-8")
    code, out = run(CHECK, w)
    msg = "evidence/S-002.yaml: -: キー「kind」が重複している（2 行目）"
    report("intake: a key written twice is an error, with its line", code == 1 and msg in out, out)
    code, out = run(VALIDATE, w)
    report("validate: a key written twice is an error, with its line", code == 1 and msg in out, out)
    ev.write_text(ev_text, encoding="utf-8")

    # broken optional files stop the build cleanly, and the site already there stays as it was
    code, out = run(BUILD, w, "--date", "2026-01-01")
    built, h = code == 0, tree_hash(w / "site")
    for rel, text in (("model/narrative.yaml", "- just a list\n"), ("model/narrative.yaml", "pages: ok\n"), ("profile.yaml", "- x\n")):
        p = w / rel
        keep = p.read_text(encoding="utf-8")
        p.write_text(text, encoding="utf-8")
        code, out = run(BUILD, w, "--date", "2026-01-02")
        report(f"build refuses {rel} written as {text.strip()!r} without a traceback and keeps the old site",
               built and code == 1 and "Traceback" not in out and "ビルドしない" in out and tree_hash(w / "site") == h, out)
        p.write_text(keep, encoding="utf-8")

    # a later stage's file next to a missing one: refused unless --stage says the partial build is intended
    (w / "model" / "cq.yaml").unlink()
    code, out = run(BUILD, w, "--date", "2026-01-02")
    report("build refuses a missing file before a later stage's file and keeps the old site",
           built and code == 1 and "model/cq.yaml がない" in out and "--stage 6" in out and tree_hash(w / "site") == h
           and not (w / "site.new").exists(), out)
    code, out = run(BUILD, w, "--stage", "6", "--date", "2026-01-02")
    report("--stage builds the intended partial model", code == 0 and "stage 6" in out, out)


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


def state_checks(tmp, base):
    """Terminal states are declared, not guessed; the event table agrees with the policy wiring."""
    code, out = run(BUILD, base, "--date", "2026-01-01")
    dm = (base / "site" / "data-model.html").read_text(encoding="utf-8")
    finals = re.findall(r'<g class="dg-node dg-state final" data-node="([^"]+)"', dm)
    report("declared terminal states are double-framed, nothing else is", code == 0 and sorted(finals) == ["取消", "取消", "完了"]
           and "dg-state undefined" not in dm and "遷移が未定義" not in dm, out + str(finals))
    w = tmp / "deadend"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    c = ld(w / "model" / "concepts.yaml")
    e = c["entities"][2]
    e["transitions"] = [t for t in e["transitions"] if t["from"] != "着手"]
    dump(w / "model" / "concepts.yaml", c)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    dm = (w / "site" / "data-model.html").read_text(encoding="utf-8")
    report("an undeclared dead end is drawn dashed with a note, not as a final state",
           code == 0 and 'dg-state undefined" data-node="着手"' in dm and 'dg-state final" data-node="着手"' not in dm
           and "遷移が未定義: 着手" in dm, out)
    w = tmp / "consumers"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    d = ld(w / "model" / "domain.yaml")
    next(ev for ev in d["events"] if ev["id"] == "DE-002").pop("consumers")
    dump(w / "model" / "domain.yaml", d)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    dom = (w / "site" / "domain-model.html").read_text(encoding="utf-8")
    row = re.search(r'id="DE-002".*?</tr>', dom, re.S)
    report("event table lists the policies derived from when once", code == 0 and row is not None and row.group(0).count('href="#PL-01"') == 1, out)


def rule_checks(tmp, base):
    """A business rule has one card, listing where it applies; the places that apply it link to it with its statement."""
    w = tmp / "rules"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site", "site-share"))
    code, out = run(BUILD, w, "--date", "2026-01-01")
    page = lambda name: (w / "site" / name).read_text(encoding="utf-8") if code == 0 else ""
    dom, fns, flows = page("domain-model.html"), page("functions.html"), page("flows.html")
    card = re.search(r'<article class="card rule" id="BR-001".*?</article>', dom, re.S)
    card = card.group(0) if card else ""
    report("a business rule has a card on domain-model.html with its statement and every place that applies it",
           code == 0 and "<h3>着手済みの製造指図は取り消せない。</h3>" in card
           and all(f'data-id="{i}"' in card for i in ("AG-01", "AT-005", "BF-03-S03", "F-009")), out + card)
    f009 = re.search(r'<article class="card fn" id="F-009".*?</article>', fns, re.S)
    f009 = f009.group(0) if f009 else ""
    report("a function's rule links to the rule card and shows its statement",
           'href="domain-model.html#BR-001"' in f009 and "は取り消せない。</span>" in f009, f009)
    report("a flow step shows its branch states, the rule and the state it sets",
           flows.count('href="domain-model.html#BR-001"') >= 1 and "を<b>取消</b>にする" in flows and "が<b>着手</b>" in flows, out)


def cq_checks(tmp, base):
    """Competency question cases: the validator computes them and the ontology page shows each one with its result."""
    w = tmp / "cq"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site"))
    code, out = run(BUILD, w, "--date", "2026-01-01")
    cases = ld(w / "model" / "_report.yaml").get("cq_cases") or {}
    c12, c11 = (cases.get("CQ-012") or [{}])[0], (cases.get("CQ-011") or [{}])[0]
    report("CQ case: the validator computes 80 from the sample's stock records and records it",
           code == 0 and c12.get("result") == "pass" and c12.get("computed") == 80, out + str(cases))
    onto = (w / "site" / "ontology.html").read_text(encoding="utf-8") if code == 0 else ""

    def item(cid):
        m = re.search(rf'<li class="cq" id="{cid}".*?</li>', onto, re.S)
        return m.group(0) if m else ""
    li12, li11 = item("CQ-012"), item("CQ-011")
    report("ontology page shows the case as a table, the aggregate, the unit and 合格",
           'class="cq-given"' in li12 and "2026-03-31T10:00" in li12 and "cq-pass" in li12 and "合格" in li12
           and "合計を求める" in li12 and "<b>品目</b>・<b>所有者</b>・<b>保管場所</b>・<b>単位</b>ごとに答える" in li12, li12[:2000])
    report("a case the validator does not compute is shown as 手で確かめる with the reason",
           c11.get("result") == "not_evaluated" and "手で確かめる" in li11 and "リンクをたどる計算はしない" in li11, li11[:2000])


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
    text = site_text(evil, "site-share")
    leaked = [s for s in secrets if s in text]
    report("--share leaves only the IDs of restricted sources", code == 0 and not leaked and "EV-001-0001" in text
           and "共有では伏せる引用" not in text and "共有用" in text, out + f"\nleaked: {leaked[:3]}")
    code, out = run(BUILD, evil, "--share", "--link-sources")
    report("--share with --link-sources is refused", code == 2 and "同時に使えない" in out, out)

    source_link_checks(tmp, base)
    share_checks(tmp, base)
    swap_checks(tmp, base)
    tools_copy_checks(tmp, base)


def share_checks(tmp, base):
    """--share: a restricted source and its evidence show their ID and nothing else, in every file."""
    w = tmp / "share"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site", "site-share"))
    src = ld(w / "sources" / "index.yaml")
    src[0]["sensitivity"] = "restricted"   # S-001
    src[3]["sensitivity"] = "restricted"   # S-004 (skipped, with a skip_reason)
    src[3]["skip_reason"] = "秘匿の転記理由ZZ"
    dump(w / "sources" / "index.yaml", src)
    ev = ld(w / "evidence" / "S-001.yaml")
    ev[0]["quote"] = "秘匿の引用QQ"
    ev[0]["locator"] = "秘匿の場所LL"
    dump(w / "evidence" / "S-001.yaml", ev)
    code, out = run(BUILD, w, "--date", "2026-01-01")
    h_internal = tree_hash(w / "site")
    code2, out2 = run(BUILD, w, "--date", "2026-01-01", "--share")
    share = w / "site-share"
    texts = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(share.rglob("*")) if p.is_file())
    sentinels = [src[0]["path"], src[0]["summary"], src[3]["path"], src[3]["summary"], "秘匿の転記理由ZZ", ev[0]["statement"],
                 "秘匿の引用QQ", "秘匿の場所LL"]
    leaked = [x for x in sentinels if x in texts]
    report("--share writes only site-share/ and no restricted metadata appears in any file of it",
           code == 0 and code2 == 0 and not leaked and h_internal == tree_hash(w / "site"), out + out2 + f"\nleaked: {leaked}")
    report("--share output has no _lint files, and the build still prints the lint count",
           not list(share.glob("_lint*")) and "lint hits" in out2 and "_lint" not in out2, out2)
    report("the internal site keeps its lint files and its restricted-source details",
           (w / "site" / "_lint.txt").is_file() and "秘匿の転記理由ZZ" in (w / "site" / "sources.html").read_text(encoding="utf-8"))
    srow = re.search(r'<tr[^>]*>(?:(?!</tr>).)*id="S-001"(?:(?!</tr>).)*</tr>', (share / "sources.html").read_text(encoding="utf-8"), re.S)
    report("a restricted source row holds nothing but its ID in --share",
           bool(srow) and set(re.sub(r"<[^>]+>", "|", srow.group(0)).replace("\n", "").split("|")) - {"", "S-001", "（非公開）", "―"} == set(), srow and srow.group(0))
    warn = re.search(r"WARN .*", out2)
    rs = {r["id"] for r in ev}   # evidence of S-001 (S-004 has none)
    listed = re.findall(r"\b[A-Z]{1,4}-\d{2,3}(?:-S\d+)?\b", warn.group(0)) if warn else []

    def find(o, iid):
        if isinstance(o, dict):
            if o.get("id") == iid:
                return o
            o = list(o.values())
        for v in (o if isinstance(o, list) else []):
            r = find(v, iid)
            if r:
                return r
    found = None
    for n in ("overview", "glossary", "concepts", "domain", "flows", "functions", "ontology", "cq"):
        found = found or (listed and find(ld(w / "model" / f"{n}.yaml"), listed[0]))
    cited = set((found or {}).get("refs", [])) | set((found or {}).get("as_is_refs", []))
    report("--share warns about model items that rest only on restricted sources",
           bool(listed) and bool(cited) and cited <= rs, out2 + f"\nlisted {listed[:3]} cited {cited}")
    code, out = run(BUILD, w, "--date", "2026-01-01")
    report("an internal build after --share leaves site-share/ alone",
           code == 0 and (w / "site-share" / "index.html").is_file() and not (w / "site-share.new").exists(), out)


def swap_checks(tmp, base):
    """If the swap of site.new/ into site/ fails half way, the previous site is put back."""
    w = tmp / "swap"
    shutil.copytree(base, w, ignore=shutil.ignore_patterns("site", "site-share"))
    code, out = run(BUILD, w, "--date", "2026-01-01")
    h = tree_hash(w / "site")
    harness = tmp / "swap_harness.py"
    harness.write_text(
        "import pathlib, runpy, sys\n"
        "orig, n = pathlib.Path.rename, [0]\n"
        "def rename(self, target):\n"
        "    n[0] += 1\n"
        "    if n[0] == 2:\n"
        "        raise OSError('simulated failure')\n"
        "    return orig(self, target)\n"
        "pathlib.Path.rename = rename\n"
        "sys.argv = [sys.argv[1]] + sys.argv[2:]\n"
        f"runpy.run_path({str(BUILD)!r}, run_name='__main__')\n", encoding="utf-8")
    code2, out2 = run(harness, BUILD, w, "--date", "2026-01-02")
    report("a failed swap exits 1, restores the previous site and says where the new output is",
           code == 0 and code2 == 1 and tree_hash(w / "site") == h and (w / "site.new").is_dir() and "site.new" in out2
           and not (w / "site.old").exists(), out2)


def tools_copy_checks(tmp, base):
    """How users run it: build.py copied into sumidashi/tools/ with validate.py, diagrams.py and assets/."""
    ws = tmp / "tools-copy" / "sumidashi"
    shutil.copytree(base, ws, ignore=shutil.ignore_patterns("site", "site-share"))
    tools = ws / "tools"
    tools.mkdir()
    for f in (BUILD, VALIDATE, BUILD.parent / "diagrams.py"):
        shutil.copyfile(f, tools / f.name)
    shutil.copytree(BUILD.parent.parent / "assets", tools / "assets")
    code, out = run(tools / "build.py", ws, "--date", "2026-01-01", cwd=tmp)
    code_ref, out_ref = run(BUILD, base, "--date", "2026-01-01")
    report("build.py runs from a copied sumidashi/tools/ folder and gives the same site",
           code == 0 and tree_hash(ws / "site") == tree_hash(base / "site"), out)


def source_link_checks(tmp, base):
    """--link-sources: a source that is itself an .html file is a source link, not a generated page."""
    proj = tmp / "proj-html"
    ws = make_project(base, proj)
    src = ld(ws / "sources" / "index.yaml")
    src[0]["path"] = "docs/spec.html"
    dump(ws / "sources" / "index.yaml", src)
    (proj / "docs" / "spec.html").write_text("<p>spec</p>\n", encoding="utf-8")
    code, out = run(BUILD, ws, "--date", "2026-01-01", "--link-sources", cwd=tmp)
    report("--link-sources accepts an existing .html source", code == 0 and "link problems 0" in out, out)
    (proj / "docs" / "spec.html").unlink()
    code, out = run(BUILD, ws, "--date", "2026-01-01", "--link-sources", cwd=tmp)
    report("--link-sources reports a missing .html source", code == 1 and "資料ファイルがない: ../../docs/spec.html" in out, out)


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
        extract_checks(tmp, base)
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

        loading_checks(tmp, base)
        baseline_checks(tmp, base)
        rule_checks(tmp, base)
        build_checks(tmp, base)
        state_checks(tmp, base)
        cq_checks(tmp, base)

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
