#!/usr/bin/env python3
"""Check the intake evidence base (sources, evidence, questions).

Usage: python check_intake.py [BLUEPRINT_DIR] [--final]

--final: also fail on sources still `pending` (use before the intake gate).
Prints one line per problem; exit code 1 on errors. Requires PyYAML only.
"""
import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

SRC_RE = re.compile(r"^S-(\d{3,}|USER)$")
EV_RE = re.compile(r"^EV-(\d{3,}|USER)-\d{4,}$")
SRC_KIND = {"document", "spreadsheet", "slide", "code", "schema", "data", "requirement",
            "notes", "image", "diagram", "other"}
TENSE = {"as-is", "to-be", "mixed", "unknown"}
EV_KIND = {"term", "actor", "external-system", "entity", "attribute", "relationship", "state",
           "rule", "event", "task", "function", "screen", "report", "interface", "pain", "goal",
           "constraint", "nfr", "volume", "decision"}
# Heuristics for things that must never be copied into evidence.
SECRET_RE = re.compile(
    r"(password|passwd|pwd|secret|api[_-]?key|token|パスワード|暗証)\s*[:=＝]\s*\S+"
    r"|(jdbc|mysql|postgres(ql)?|mongodb|sqlserver)://\S+"
    r"|AKIA[0-9A-Z]{16}", re.I)
PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|0\d{1,4}-\d{1,4}-\d{3,4}")


def as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="blueprint")
    ap.add_argument("--final", action="store_true")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    root = Path(args.root)
    errors, warnings = [], []

    def err(f, i, m):
        errors.append(f"ERROR {f}: {i or '-'}: {m}")

    def warn(f, i, m):
        warnings.append(f"WARN  {f}: {i or '-'}: {m}")

    def load(p, label):
        try:
            with p.open(encoding="utf-8") as fh:
                return yaml.safe_load(fh)
        except (yaml.YAMLError, OSError) as e:
            err(label, None, f"読めない: {str(e).splitlines()[0]}")
            return None

    idx = root / "sources" / "index.yaml"
    if not idx.exists():
        sys.exit(f"{idx} がない")
    sources = {}
    for s in as_list(load(idx, "sources/index.yaml")):
        lab = "sources/index.yaml"
        if not isinstance(s, dict) or not s.get("id"):
            err(lab, None, "id のない要素がある")
            continue
        sid = s["id"]
        if not SRC_RE.match(sid):
            err(lab, sid, "ID の形式が不正（S-### または S-USER）")
        if sid in sources:
            err(lab, sid, "ID が重複している")
        sources[sid] = s
        for f in ("path", "kind", "tense", "authority", "summary", "status"):
            if not s.get(f):
                err(lab, sid, f"必須項目 {f} がない")
        for f, allowed in (("kind", SRC_KIND), ("tense", TENSE), ("authority", {"high", "medium", "low"}),
                           ("status", {"pending", "extracted", "skipped"})):
            if s.get(f) and s[f] not in allowed:
                err(lab, sid, f"{f}: 「{s[f]}」は不正な値")
        if s.get("sensitivity") and s["sensitivity"] not in ("normal", "restricted"):
            err(lab, sid, "sensitivity は normal | restricted")
        if s.get("status") == "skipped" and not s.get("skip_reason"):
            err(lab, sid, "skipped には skip_reason が必要")
        if s.get("status") == "pending":
            (err if args.final else warn)(lab, sid, "まだ抽出していない（pending）")
        if s.get("dated") and not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", str(s["dated"])):
            err(lab, sid, "dated は YYYY-MM または YYYY-MM-DD（不明なら書かない）")
    for sid, s in sources.items():
        for f in ("derived_from", "version_of", "superseded_by"):
            if s.get(f) and s[f] not in sources:
                err("sources/index.yaml", sid, f"{f}: {s[f]} が存在しない")
    if "S-USER" not in sources:
        warn("sources/index.yaml", None, "S-USER（会話・ゲートでの回答）がまだない")

    evidence = {}
    evdir = root / "evidence"
    for p in sorted(evdir.glob("*.yaml")) if evdir.exists() else []:
        if p.name.startswith("_"):
            continue
        lab = f"evidence/{p.name}"
        file_sid = p.stem
        if file_sid not in sources:
            err(lab, None, f"ファイル名 {file_sid} に対応するソースがない")
        for r in as_list(load(p, lab)):
            if not isinstance(r, dict) or not r.get("id"):
                err(lab, None, "id のない記録がある")
                continue
            eid = r["id"]
            m = EV_RE.match(eid)
            if not m:
                err(lab, eid, "ID の形式が不正（EV-<ソース番号>-####）")
            elif f"S-{m.group(1)}" != file_sid:
                err(lab, eid, f"ID のソース番号がファイル {file_sid} と一致しない")
            if eid in evidence:
                err(lab, eid, "ID が重複している")
            evidence[eid] = r
            for f in ("source", "locator", "kind", "statement", "tense", "confidence"):
                if not r.get(f):
                    err(lab, eid, f"必須項目 {f} がない")
            if r.get("source") and r["source"] != file_sid:
                err(lab, eid, f"source が {r['source']} だがファイルは {file_sid}")
            if r.get("kind") and r["kind"] not in EV_KIND:
                err(lab, eid, f"kind: 「{r['kind']}」は不正な値")
            if r.get("tense") and r["tense"] not in TENSE:
                err(lab, eid, f"tense: 「{r['tense']}」は不正な値")
            if r.get("confidence") and r["confidence"] not in ("grounded", "inferred"):
                err(lab, eid, "confidence は grounded | inferred")
            for f in ("quote", "statement"):
                v = str(r.get(f) or "")
                if SECRET_RE.search(v):
                    err(lab, eid, f"{f} に資格情報や接続文字列らしきものがある。削除して事実だけを書く")
                elif PII_RE.search(v):
                    warn(lab, eid, f"{f} に個人情報らしきもの（メール・電話番号）がある。記述に置き換える")
            if r.get("quote") and len(str(r["quote"])) > 120:
                warn(lab, eid, "quote が長い（短い逐語の抜粋にする）")
    for sid, s in sources.items():
        if s.get("status") == "extracted" and not (evdir / f"{sid}.yaml").exists():
            err("sources/index.yaml", sid, "extracted なのに evidence ファイルがない")

    qp = root / "questions.yaml"
    types = {"Q": "question", "A": "assumption", "C": "conflict"}
    seen = set()
    for q in as_list(load(qp, "questions.yaml")) if qp.exists() else []:
        lab = "questions.yaml"
        qid = q.get("id") if isinstance(q, dict) else None
        if not qid or not re.fullmatch(r"[QAC]-\d{3,}", str(qid)):
            err(lab, qid, "ID は Q-/A-/C- + 3桁以上")
            continue
        if qid in seen:
            err(lab, qid, "ID が重複している")
        seen.add(qid)
        if q.get("type") != types[qid[0]]:
            err(lab, qid, f"type は {types[qid[0]]}（接頭辞と一致させる）")
        for f in ("topic", "detail", "severity", "status"):
            if not q.get(f):
                err(lab, qid, f"必須項目 {f} がない")
        if qid[0] in "QC" and not q.get("ask"):
            err(lab, qid, "ask（一文で答えられる質問）がない")
        if qid[0] in "AC" and not q.get("recommendation"):
            err(lab, qid, "recommendation がない")
        for e in as_list(q.get("evidence")):
            if e not in evidence:
                err(lab, qid, f"evidence: {e} が存在しない")
        if q.get("status") == "answered":
            for f in ("answer", "answered_by", "answered_at", "answer_evidence"):
                if not q.get(f):
                    err(lab, qid, f"answered には {f} が必要")
            ae = q.get("answer_evidence")
            if ae and (ae not in evidence or not str(ae).startswith("EV-USER-")):
                err(lab, qid, "answer_evidence は evidence/S-USER.yaml にある記録にする")
        if q.get("status") == "open" and q.get("severity") == "blocking":
            warn(lab, qid, "未回答のブロッキング事項")

    for line in errors + warnings:
        print(line)
    n_pending = sum(1 for s in sources.values() if s.get("status") == "pending")
    print(f"sources {len(sources)} (pending {n_pending}), evidence {len(evidence)}, "
          f"questions {len(seen)}: errors {len(errors)}, warnings {len(warnings)}")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
