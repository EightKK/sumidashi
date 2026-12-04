#!/usr/bin/env python3
"""Check the intake evidence base (sources, evidence, questions).

Usage: python check_intake.py [SUMIDASHI_DIR] [--final] [--record]

--final: also fail on sources still `pending` (use before the intake gate).
--record: when there are no errors, record a fingerprint (SHA-256) of every extracted source's
  files in sources/_fingerprints.yaml. Later runs warn about source files that changed or
  disappeared since, so they can be read again and their evidence corrected.
Prints one line per problem; exit code 1 on errors. Requires PyYAML only.
"""
import argparse
import hashlib
import re
import sys
import traceback
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

VERSION = "1.3.0"
SRC_RE = re.compile(r"^S-(\d{3,}|USER)$")
EV_RE = re.compile(r"^EV-(\d{3,}|USER)-\d{4,}$")
# validate.py (sumidashi-modeling) checks sources and evidence against the same sets: keep them identical.
SRC_KIND = {"document", "spreadsheet", "slide", "code", "schema", "data", "requirement",
            "notes", "image", "diagram", "other"}
TENSE = {"as-is", "to-be", "mixed", "unknown"}
EV_KIND = {"term", "actor", "external-system", "entity", "attribute", "relationship", "state",
           "rule", "event", "task", "function", "screen", "report", "interface", "pain", "goal",
           "constraint", "nfr", "volume", "decision"}
# Fields that must be strings (IDs, enums, paths) and fields that must be lists of strings. Not `dated`
# (an unquoted 2026-12-02 is read as a date, which is fine) nor `locator` (a page number may be a number).
SRC_STR = ("id", "path", "kind", "tense", "authority", "status", "derived_from", "version_of",
           "superseded_by", "sensitivity")
EV_STR = ("id", "source", "kind", "tense", "confidence")
Q_STR = ("id", "type", "severity", "status", "answer_evidence", "cq")
Q_LISTS = ("evidence", "affects")
# Heuristics for things that must never be copied into evidence.
SECRET_RE = re.compile(
    r"(password|passwd|pwd|secret|api[_-]?key|token|パスワード|暗証)\s*[:=＝]\s*\S+"
    r"|(jdbc|mysql|postgres(ql)?|mongodb|sqlserver)://\S+"
    r"|AKIA[0-9A-Z]{16}", re.I)
PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|0\d{1,4}-\d{1,4}-\d{3,4}")


def as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


class UniqueKeyLoader(yaml.SafeLoader):
    """yaml.safe_load that also notes every key written twice in one mapping, where safe_load
    silently keeps the last value. Mirrors the class in validate.py: this script also runs on its own."""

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


def short(v, n=40):
    s = str(v)
    return s if len(s) <= n else s[:n] + "…"


def project_root(root: Path):
    """Where source paths start: profile.yaml's source_root (relative to the workspace) when the
    workspace sits outside the project that holds the materials, else the folder that holds sumidashi/."""
    try:
        with (root / "profile.yaml").open(encoding="utf-8") as fh:
            prof = load_unique(fh)[0] or {}   # profile.yaml itself is checked by validate.py
    except (OSError, yaml.YAMLError):
        prof = {}
    sr = prof.get("source_root") if isinstance(prof, dict) else None
    return (root / sr).resolve() if isinstance(sr, str) and sr.strip() else root.resolve().parent


def file_hash(p: Path):
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def source_files(project: Path, s):
    """(files, missing) for a source: files = [(path relative to the project, Path)] over its path or members
    (a folder counts every file in it); missing = the first path that does not exist, else None.
    None when the source has no local file (the conversation, a URL)."""
    paths = as_list(s.get("members")) or as_list(s.get("path"))
    if not paths or any(not isinstance(p, str) or p == "conversation" or re.match(r"^[a-z]+://", p) for p in paths):
        return None
    files = []
    folder = s.get("path") if isinstance(s.get("path"), str) else ""
    for rel in paths:
        p = project / rel
        if not p.exists() and s.get("members") and folder and (project / folder / rel).exists():
            rel = f"{folder.rstrip('/')}/{rel}"   # a member written relative to the source's folder
            p = project / rel
        if p.is_file():
            files.append((rel, p))
        elif p.is_dir():
            files += [(f.relative_to(project).as_posix(), f) for f in sorted(p.rglob("*"))
                      if f.is_file() and not any(part.startswith(".") for part in f.relative_to(p).parts)]
        else:
            return files, rel
    return files, None


def source_fingerprint(project: Path, s):
    """SHA-256 over a source's files (its path, or its members; a folder counts every file in it).
    None when the source has no local file (the conversation, a URL) or a file is missing."""
    found = source_files(project, s)
    if found is None:
        return None
    files, missing = found
    if missing:
        return {"missing": missing}
    h = hashlib.sha256()
    for rel, p in sorted(files):
        h.update(f"{rel}\0{file_hash(p)}\n".encode("utf-8"))
    return {"sha256": h.hexdigest(), "files": len(files)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="sumidashi")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--record", action="store_true", help="record fingerprints of the extracted sources' files")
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
                data, dups = load_unique(fh)
        except (yaml.YAMLError, OSError) as e:
            err(label, None, f"読めない: {str(e).splitlines()[0]}")
            return None
        for key, line in dups:
            err(label, None, f"キー「{short(key)}」が重複している（{line} 行目）")
        return data

    def records(data, label, strs, lists=()):
        """The mapping elements of a list file, with fields of the wrong type reported and dropped."""
        if data is None:
            return []
        if not isinstance(data, list):
            err(label, None, "リストで書く（各要素を「- 」で始める）")
            data = [data]
        out = []
        for r in data:
            if not isinstance(r, dict):
                err(label, None, f"各要素はマッピング（キー: 値）で書く: 「{short(r)}」")
                continue
            r = dict(r)
            rid = r.get("id") if isinstance(r.get("id"), str) else None
            for f in strs:
                if r.get(f) is not None and not isinstance(r[f], str):
                    err(label, rid, f"{f}: 「{short(r[f])}」は文字列で書く")
                    r[f] = None
            for f in lists:
                v = r.get(f)
                if v is None:
                    continue
                if not isinstance(v, list):
                    v = [v]
                good = [x for x in v if isinstance(x, str) and x.strip()]
                if len(good) != len(v):
                    err(label, rid, f"{f}: 要素は ID の文字列で書く（空の要素や文字列でない要素がある）")
                r[f] = good
            out.append(r)
        return out

    idx = root / "sources" / "index.yaml"
    if not idx.exists():
        sys.exit(f"{idx} がない")
    sources = {}
    for s in records(load(idx, "sources/index.yaml"), "sources/index.yaml", SRC_STR):
        lab = "sources/index.yaml"
        if not s.get("id"):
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
        if s.get("members") is not None and not (isinstance(s["members"], list) and all(isinstance(m, str) for m in s["members"])):
            err(lab, sid, "members はパスの文字列のリストで書く")
    for sid, s in sources.items():
        for f in ("derived_from", "version_of", "superseded_by"):
            if s.get(f) and s[f] not in sources:
                err("sources/index.yaml", sid, f"{f}: {s[f]} が存在しない")

    def restricted_origin(sid, depth=0):
        """The restricted source this one is derived from or a version of, if any."""
        s = sources.get(sid) or {}
        for f in ("derived_from", "version_of"):
            up = s.get(f)
            if up and up != sid and depth < 20:
                if (sources.get(up) or {}).get("sensitivity") == "restricted":
                    return up
                found = restricted_origin(up, depth + 1)
                if found:
                    return found
        return None
    for sid, s in sources.items():
        origin = restricted_origin(sid)
        if origin and s.get("sensitivity") != "restricted":
            warn("sources/index.yaml", sid, f"{origin}（restricted）から派生した資料なので、サイトでも restricted として扱う。"
                                           "明示するなら sensitivity: restricted を書く")
    if "S-USER" not in sources:
        warn("sources/index.yaml", None, "S-USER（会話・ゲートでの回答）がまだない")

    evidence = {}
    per_source = {}
    evdir = root / "evidence"
    for p in sorted(evdir.glob("*.yaml")) if evdir.exists() else []:
        if p.name.startswith("_"):
            continue
        lab = f"evidence/{p.name}"
        file_sid = p.stem
        if file_sid not in sources:
            err(lab, None, f"ファイル名 {file_sid} に対応するソースがない")
        recs = records(load(p, lab), lab, EV_STR)
        per_source[file_sid] = len(recs)
        for r in recs:
            if not r.get("id"):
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
        if s.get("status") != "extracted":
            continue
        if not (evdir / f"{sid}.yaml").exists():
            err("sources/index.yaml", sid, "extracted なのに evidence ファイルがない")
        elif not per_source.get(sid):
            err("sources/index.yaml", sid, "extracted なのに根拠の記録が1件もない（記録すべき事実がないなら skipped にして理由を書く）")

    qp = root / "questions.yaml"
    types = {"Q": "question", "A": "assumption", "C": "conflict"}
    seen = set()
    for q in records(load(qp, "questions.yaml"), "questions.yaml", Q_STR, Q_LISTS) if qp.exists() else []:
        lab = "questions.yaml"
        qid = q.get("id")
        if not qid or not re.fullmatch(r"[QAC]-\d{3,}", qid):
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
        if (qid[0] in "AC" or q.get("status") == "assumed") and not q.get("recommendation"):
            err(lab, qid, "recommendation がない（assumed なら、仮定として進める内容をここに書く）")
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

    # source files changed since they were read (fingerprints from an earlier --record)
    project = project_root(root)
    fp_path = root / "sources" / "_fingerprints.yaml"
    extracted = {sid: s for sid, s in sources.items() if s.get("status") == "extracted"}
    if fp_path.exists() and not args.record:
        known = load(fp_path, "sources/_fingerprints.yaml")
        known = known if isinstance(known, dict) else {}
        unrecorded = []
        for sid, s in extracted.items():
            now = source_fingerprint(project, s)
            if now is None:
                continue
            old = known.get(sid)
            if "missing" in now:
                warn("sources/index.yaml", sid, f"資料ファイル {now['missing']} が見つからない（移動・削除されたか確かめる）")
            elif not isinstance(old, dict):
                unrecorded.append(sid)
            elif old.get("sha256") != now["sha256"]:
                warn("sources/index.yaml", sid, "記録した後に資料ファイルが変わった。読み直して根拠を訂正・追加し、"
                                                "--record で記録し直す（モデル側の影響は validate.py が示す）"
                                                + (f"。extract.py {sid} を再実行すると読み直す箇所と根拠が分かる"
                                                   if (root / "sources" / "derived" / sid / "extract.yaml").exists() else ""))
        if unrecorded:
            warn("sources/_fingerprints.yaml", None, f"指紋を記録していない抽出済み資料 {len(unrecorded)} 件: {', '.join(unrecorded)}"
                                                    "（読み終えたら --record で記録する）")

    for line in errors + warnings:
        print(line)
    n_pending = sum(1 for s in sources.values() if s.get("status") == "pending")
    print(f"sources {len(sources)} (pending {n_pending}), evidence {len(evidence)}, "
          f"questions {len(seen)}: errors {len(errors)}, warnings {len(warnings)}")
    if args.record:
        if errors:
            print("エラーがあるので資料の指紋は記録しない")
        else:
            rec, missing = {}, []
            for sid, s in sorted(extracted.items()):
                fpr = source_fingerprint(project, s)
                if fpr is None:
                    continue
                if "missing" in fpr:
                    missing.append(f"{sid}（{fpr['missing']}）")
                else:
                    rec[sid] = fpr
            with fp_path.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write("# check_intake.py --record: fingerprints of the extracted sources' files. Do not edit.\n")
                yaml.safe_dump(rec, fh, allow_unicode=True, sort_keys=True)
            print(f"資料の指紋を記録した: {fp_path}（{len(rec)} 件）" + (f"。ファイルが見つからず記録できない: {', '.join(missing)}" if missing else ""))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:   # one diagnostic line instead of a traceback
        where = traceback.extract_tb(e.__traceback__)[-1]
        print(f"ERROR -: -: 想定外の入力で検査が止まった（{type(e).__name__}: {short(e, 120)}、check_intake.py {where.lineno} 行）。"
              "ほかのエラーを直して再実行し、それでも出るなら check_intake.py の不具合として報告する")
        sys.exit(1)
