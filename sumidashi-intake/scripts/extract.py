#!/usr/bin/env python3
"""Mechanical extraction of DDL and Excel sources for sumidashi-intake.

Usage: python extract.py [SUMIDASHI_DIR] [S-ID ...]

Without IDs, every source whose kind is `schema` or `spreadsheet` (or whose file is .sql/.ddl/.xlsx/.xlsm).
Writes sources/derived/<S-ID>/extract.yaml (items with key, locator and content, plus `unprocessed`: what was
not read) and, for spreadsheets, one TSV per sheet. When the file changed since the last extraction it also writes
changes.yaml and lists the evidence records to read again. Standard library + PyYAML only.
"""
import argparse
import datetime as dt
import hashlib
import posixpath
import re
import sys
import traceback
import zipfile
import xml.etree.ElementTree as ET
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")
import check_intake as ci

VERSION = "1.0.0"
DDL_EXT = {".sql", ".ddl"}
XLSX_EXT = {".xlsx", ".xlsm"}
MAX_ROWS, MAX_COLS = 2000, 100      # per-sheet cap of the TSV dump
MAX_CELL_CHANGES = 300


# ---------------------------------------------------------------- small helpers

def col_num(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def col_letters(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


CELL_RE = re.compile(r"^\$?([A-Z]+)\$?(\d+)$")


def split_addr(a):
    m = CELL_RE.match(a)
    return int(m.group(2)), col_num(m.group(1))


def range_text(r1, c1, r2, c2):
    a = f"{col_letters(c1)}{r1}"
    return a if (r1, c1) == (r2, c2) else f"{a}:{col_letters(c2)}{r2}"


def sheet_loc(name, rng=None):
    return f"シート『{name}』" + (f"!{rng}" if rng else "")


def line_loc(fname, a, b):
    return f"{fname}:{a}" if a == b else f"{fname}:{a}-{b}"


def dump_yaml(path, data, header=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        if header:
            fh.write(header + "\n")
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False, default_flow_style=False, width=4096)


def short(v, n=60):
    s = str(v)
    return s if len(s) <= n else s[:n] + "…"


# ---------------------------------------------------------------- DDL

Tok = namedtuple("Tok", "typ val pos end line endline hard")
WORD_RE = re.compile(r"[^\W\d][\w$#]*")
NUM_RE = re.compile(r"\d+(?:\.\d+)?")
DOLLAR_RE = re.compile(r"\$[A-Za-z_]*\$")
DELIM_RE = re.compile(r"[ \t]*DELIMITER[ \t]+(\S+)[ \t]*(?:\r?\n|$)", re.I)
SLASH_RE = re.compile(r"[ \t]*(?:/|GO)[ \t]*(?:\r?\n|$)", re.I)
STARTERS = {"CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "COMMENT", "GRANT", "REVOKE", "SET", "SELECT",
            "COMMIT", "USE", "TRUNCATE", "DELIMITER"}
OBJECTS = {"TABLE", "VIEW", "INDEX", "PROCEDURE", "FUNCTION", "TRIGGER", "PACKAGE", "SEQUENCE", "TYPE", "SCHEMA",
           "DATABASE", "EVENT", "EXTENSION", "DOMAIN", "SYNONYM", "TABLESPACE", "ROLE", "USER"}
PROC_OBJECTS = {"PROCEDURE", "FUNCTION", "TRIGGER", "PACKAGE", "EVENT", "TYPE"}
COL_STOP = {"NOT", "NULL", "DEFAULT", "PRIMARY", "UNIQUE", "REFERENCES", "CHECK", "COMMENT", "CONSTRAINT",
            "AUTO_INCREMENT", "AUTOINCREMENT", "GENERATED", "COLLATE", "IDENTITY", "CHARACTER", "CHARSET", "ON"}
DEFAULT_STOP = COL_STOP - {"NULL", "DEFAULT", "CHARACTER"}


def lex(text):
    """Tokens of a SQL script. Comments are dropped; `;` becomes a `semi` token (the terminator in force:
    `DELIMITER` lines are followed, a line holding only `/` or `GO` ends a statement hard)."""
    toks, i, n, line, delim, bol = [], 0, len(text), 1, ";", True

    def add(typ, val, a, b, l0, l1, hard=False):
        toks.append(Tok(typ, val, a, b, l0, l1, hard))

    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            bol = True
            continue
        if c in " \t\r":
            i += 1
            continue
        if bol:
            m = DELIM_RE.match(text, i)
            if m:
                delim = m.group(1)
                i = m.end()
                line += 1
                continue
            m = SLASH_RE.match(text, i)
            if m:
                add("semi", "/", i, m.end(), line, line, True)
                i = m.end()
                line += 1
                continue
        bol = False
        if text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += text.count("\n", i, j)
            i = j
            continue
        if delim != ";" and text.startswith(delim, i):
            add("semi", delim, i, i + len(delim), line, line)
            i += len(delim)
            continue
        if c == ";":
            add("semi" if delim == ";" else "punct", ";", i, i + 1, line, line)
            i += 1
            continue
        if c == "'":
            j, buf = i + 1, []
            while j < n:
                if text[j] == "'":
                    if text.startswith("''", j):
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(text[j])
                j += 1
            j = min(j + 1, n)
            add("str", "".join(buf), i, j, line, line + text.count("\n", i, j))
            line += text.count("\n", i, j)
            i = j
            continue
        if c in '"`' or (c == "[" and re.match(r"\[[^\W\d\]\[][^\]\[\n]*\]", text[i:i + 200])):
            close = "]" if c == "[" else c
            j = i + 1
            buf = []
            while j < n:
                if text[j] == close:
                    if close != "]" and text.startswith(close * 2, j):
                        buf.append(close)
                        j += 2
                        continue
                    break
                buf.append(text[j])
                j += 1
            j = min(j + 1, n)
            add("qident", "".join(buf), i, j, line, line + text.count("\n", i, j))
            line += text.count("\n", i, j)
            i = j
            continue
        if c == "$":
            m = DOLLAR_RE.match(text, i)
            if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
                j = text.find(m.group(0), m.end())
                j = n if j < 0 else j + len(m.group(0))
                add("dollar", text[m.end():max(m.end(), j - len(m.group(0)))], i, j, line, line + text.count("\n", i, j))
                line += text.count("\n", i, j)
                i = j
                continue
        m = WORD_RE.match(text, i)
        if m:
            w = m.group(0)
            if delim != ";" and delim in w:      # `END$$`: the custom delimiter ends the word
                w = w[:w.index(delim)] or w
            add("word", w, i, i + len(w), line, line)
            i += len(w)
            continue
        m = NUM_RE.match(text, i)
        if m:
            add("num", m.group(0), i, m.end(), line, line)
            i = m.end()
            continue
        add("punct", c, i, i + 1, line, line)
        i += 1
    return toks


def uw(t):
    return t.val.upper() if t is not None and t.typ == "word" else None


def is_ident(t):
    return t is not None and t.typ in ("word", "qident")


def object_of(toks):
    """The object type of a CREATE statement (TABLE, VIEW, PROCEDURE ...), or None."""
    if uw(toks[0]) != "CREATE":
        return None
    for t in toks[1:10]:
        if uw(t) in OBJECTS:
            return uw(t)
    return None


def split_statements(toks):
    """[(tokens, terminator token or None)]. A procedure, function, trigger or package keeps its inner `;`
    until its closing END (BEGIN/CASE open a level, END closes it, END IF/LOOP/... do not) or a hard end."""
    stmts, cur, begin, depth, dollar = [], [], False, 0, False
    for i, t in enumerate(toks):
        if t.typ == "semi":
            if cur and not t.hard:
                obj = object_of(cur)
                if obj in PROC_OBJECTS and not dollar:
                    nxt = toks[i + 1] if i + 1 < len(toks) else None
                    ends = nxt is None or (nxt.typ == "semi" and nxt.hard) or uw(nxt) in STARTERS
                    if begin and obj != "PACKAGE" and obj != "TYPE":
                        wait = depth > 0
                    else:
                        wait = not ends
                    if wait:
                        cur.append(Tok("punct", ";", t.pos, t.end, t.line, t.endline, False))
                        continue
            if cur:
                stmts.append((cur, t))
            cur, begin, depth, dollar = [], False, 0, False
            continue
        cur.append(t)
        w = uw(t)
        if t.typ == "dollar":
            dollar = True
        elif w in ("BEGIN", "CASE"):
            begin = begin or w == "BEGIN"
            depth += 1
        elif w == "END":
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if uw(nxt) not in ("IF", "LOOP", "WHILE", "REPEAT", "FOR"):
                depth -= 1
    if cur:
        stmts.append((cur, None))
    return stmts


class DDL:
    def __init__(self, text, fname):
        self.text, self.fname = text, fname
        self.items, self.unprocessed = [], []
        self.keys = set()
        self.tables = {}       # lower-case name -> name as written
        self.comments = []     # (table, column or None, text, locator)
        self.last_unproc = None

    # -- output helpers
    def key(self, k):
        base, n = k, 1
        while k in self.keys:
            n += 1
            k = f"{base}#{n}"
        self.keys.add(k)
        return k

    def add(self, key, loc, **fields):
        item = {"key": self.key(key), "locator": loc}
        item.update({k: v for k, v in fields.items() if v is not None and v != []})
        self.items.append(item)
        return item

    def unproc(self, idx, a, b, reason, mergeable=False):
        last = self.last_unproc
        if mergeable and last and last["idx"] == idx - 1 and last["reason"] == reason and last["mergeable"]:
            last["b"], last["idx"] = b, idx
            return
        self.last_unproc = {"a": a, "b": b, "reason": reason, "idx": idx, "mergeable": mergeable}
        self.unprocessed.append(self.last_unproc)

    def raw(self, toks):
        return self.text[toks[0].pos:toks[-1].end] if toks else ""

    def loc(self, toks, extra=None):
        a = toks[0].line
        b = max([t.endline for t in toks] + ([extra.endline] if extra else []))
        return line_loc(self.fname, a, b)

    # -- parsing helpers
    def name_at(self, toks, i):
        parts = []
        while i < len(toks) and is_ident(toks[i]):
            parts.append(toks[i].val)
            if i + 1 < len(toks) and toks[i + 1].val == "." and toks[i + 1].typ == "punct":
                i += 2
            else:
                i += 1
                break
        return parts, i

    def paren_group(self, toks, i):
        """Tokens inside the parenthesis starting at toks[i] and the index after its closing one."""
        if i >= len(toks) or toks[i].val != "(" or toks[i].typ != "punct":
            return None, i
        d, j = 0, i
        while j < len(toks):
            if toks[j].typ == "punct" and toks[j].val == "(":
                d += 1
            elif toks[j].typ == "punct" and toks[j].val == ")":
                d -= 1
                if d == 0:
                    return toks[i + 1:j], j + 1
            j += 1
        return toks[i + 1:], len(toks)

    def split_commas(self, toks):
        out, cur, d = [], [], 0
        for t in toks:
            if t.typ == "punct" and t.val == "(":
                d += 1
            elif t.typ == "punct" and t.val == ")":
                d -= 1
            if t.typ == "punct" and t.val == "," and d == 0:
                out.append(cur)
                cur = []
            else:
                cur.append(t)
        if cur:
            out.append(cur)
        return out

    def col_list(self, toks, i):
        inner, j = self.paren_group(toks, i)
        if inner is None:
            return [], i
        cols = []
        for seg in self.split_commas(inner):
            if is_ident(seg[0]) and all(uw(t) in ("ASC", "DESC") or t.val in "()" or t.typ == "num" for t in seg[1:]):
                cols.append(seg[0].val)
            else:
                cols.append(self.raw(seg))
        return cols, j

    def type_text(self, toks):
        out, prev = "", None
        for t in toks:
            v = t.val if t.typ != "str" else f"'{t.val}'"
            if prev is not None and prev.typ in ("word", "num", "qident") and t.typ in ("word", "num", "qident"):
                out += " "
            out += v
            prev = t
        return out

    def after_word(self, toks, word, start=0):
        for i in range(start, len(toks)):
            if uw(toks[i]) == word:
                return i
        return -1

    def trailing_comment(self, toks):
        for i, t in enumerate(toks):
            if uw(t) == "COMMENT":
                j = i + 1
                if j < len(toks) and toks[j].val == "=":
                    j += 1
                if j < len(toks) and toks[j].typ == "str":
                    return toks[j].val
        return None

    def fk_tail(self, toks, i):
        """references and on_delete / on_update from `REFERENCES tbl [(cols)] ...` at toks[i]."""
        parts, j = self.name_at(toks, i + 1)
        if not parts:
            return None, j
        ref = {"table": parts[-1]}
        cols, j2 = self.col_list(toks, j)
        if cols:
            ref["columns"] = cols
            j = j2
        extra = {}
        k = j
        while k < len(toks):
            if uw(toks[k]) == "ON" and uw(toks[k + 1] if k + 1 < len(toks) else None) in ("DELETE", "UPDATE"):
                what = uw(toks[k + 1])
                words = []
                m = k + 2
                while m < len(toks) and uw(toks[m]) in ("CASCADE", "RESTRICT", "SET", "NO", "ACTION", "NULL", "DEFAULT") and len(words) < 2:
                    words.append(uw(toks[m]))
                    m += 1
                    if words[-1] in ("CASCADE", "RESTRICT", "NULL", "DEFAULT", "ACTION"):
                        break
                extra["on_" + what.lower()] = " ".join(words)
                k = m
            else:
                k += 1
        return (ref, extra), j

    # -- statements
    def create_table(self, toks, semi, idx):
        i = 1
        while i < len(toks) and uw(toks[i]) != "TABLE":
            i += 1
        i += 1
        if uw(toks[i]) == "IF" and uw(toks[i + 1]) == "NOT":
            i += 3
        parts, i = self.name_at(toks, i)
        if not parts:
            return False
        tname = parts[-1]
        if i >= len(toks) or toks[i].val != "(":
            return False        # CREATE TABLE ... AS / LIKE / PARTITION OF
        self.tables[tname.lower()] = tname
        inner, j = self.paren_group(toks, i)
        tcomment = self.trailing_comment(toks[j:])
        self.add(f"table/{tname}", self.loc(toks, semi), name=tname, schema=parts[-2] if len(parts) > 1 else None, comment=tcomment)
        n_check = 0
        for el in self.split_commas(inner):
            w0 = uw(el[0])
            cname, k = None, 0
            if w0 == "CONSTRAINT" and len(el) > 2:
                cname, k = el[1].val, 2
                w0 = uw(el[k])
            if w0 == "PRIMARY":
                cols, _ = self.col_list(el, k + 2)
                self.add(f"primary_key/{tname}", self.loc(el), table=tname, name=cname, columns=cols)
            elif w0 == "UNIQUE" or (w0 in ("KEY", "INDEX", "FULLTEXT", "SPATIAL") and el[k + 1:k + 2]):
                unique = w0 == "UNIQUE"
                k += 1
                while k < len(el) and uw(el[k]) in ("KEY", "INDEX"):
                    k += 1
                iname = None
                if k < len(el) and is_ident(el[k]):
                    iname, k = el[k].val, k + 1
                cols, _ = self.col_list(el, k)
                label = cname or iname or ",".join(cols)
                if unique:
                    self.add(f"unique/{tname}.{label}", self.loc(el), table=tname, name=cname or iname, columns=cols)
                else:
                    self.add(f"index/{tname}.{label}", self.loc(el), table=tname, name=iname, columns=cols, unique=False)
            elif w0 == "FOREIGN":
                k += 2
                fname = cname
                if k < len(el) and is_ident(el[k]):
                    fname, k = el[k].val, k + 1
                cols, k = self.col_list(el, k)
                r = self.after_word(el, "REFERENCES", k)
                got = self.fk_tail(el, r) if r >= 0 else (None, k)
                (ref, extra) = got[0] if got[0] else (None, {})
                self.add(f"foreign_key/{tname}.{fname or ','.join(cols)}", self.loc(el), table=tname, name=fname, columns=cols,
                         references=ref, **extra)
            elif w0 == "CHECK":
                n_check += 1
                inner2, _ = self.paren_group(el, k + 1)
                self.add(f"check/{tname}.{cname or '#' + str(n_check)}", self.loc(el), table=tname, name=cname,
                         expression=self.raw(inner2) if inner2 else None)
            elif w0 in ("LIKE", "PERIOD", "EXCLUDE"):
                self.unprocessed.append({"a": el[0].line, "b": el[-1].endline, "reason": f"CREATE TABLE {tname} の {w0} 句（読んでいない）",
                                         "idx": -1, "mergeable": False})
            else:
                self.column(tname, el)
        return True

    def column(self, tname, el, loc_extra=None):
        cname = el[0].val
        i = 1
        tt = []
        while i < len(el) and not (uw(el[i]) in COL_STOP):
            tt.append(el[i])
            i += 1
        ctype = self.type_text(tt) or None
        nullable, default, comment = True, None, None
        flags, cons = {}, None
        pk = uniq = False
        fk = None
        checks = 0
        while i < len(el):
            w = uw(el[i])
            if w == "CONSTRAINT" and i + 1 < len(el):
                cons = el[i + 1].val
                i += 2
                continue
            if w == "NOT" and uw(el[i + 1] if i + 1 < len(el) else None) == "NULL":
                nullable = False
                i += 2
            elif w == "NULL":
                i += 1
            elif w == "DEFAULT":
                j = i + 1
                depth = 0
                while j < len(el):
                    t = el[j]
                    if t.typ == "punct" and t.val == "(":
                        depth += 1
                    elif t.typ == "punct" and t.val == ")":
                        depth -= 1
                    if depth == 0 and j > i + 1 and uw(t) in DEFAULT_STOP:
                        break
                    j += 1
                default = self.raw(el[i + 1:j]) or None
                i = j
            elif w == "PRIMARY":
                pk = True
                nullable = False
                i += 2
            elif w == "UNIQUE":
                uniq = True
                i += 1
            elif w == "REFERENCES":
                got, i = self.fk_tail(el, i)
                fk = got
            elif w == "CHECK":
                checks += 1
                inner, i = self.paren_group(el, i + 1)
                self.pending_checks.append((tname, cname, cons, self.raw(inner) if inner else None, el))
                cons = None
            elif w == "COMMENT":
                if i + 1 < len(el) and el[i + 1].typ == "str":
                    comment = el[i + 1].val
                i += 2
            elif w in ("AUTO_INCREMENT", "AUTOINCREMENT", "IDENTITY"):
                flags["identity"] = True
                i += 1
            elif w == "GENERATED":
                flags["identity"] = True
                i += 1
            elif w in ("CHARACTER", "CHARSET", "COLLATE", "ON"):
                i += 2 if w != "CHARACTER" else 3
            else:
                i += 1
        loc = self.loc(el)
        self.add(f"column/{tname}.{cname}", loc, table=tname, name=cname, type=ctype, nullable=nullable, default=default,
                 comment=comment, **flags)
        if pk:
            self.add(f"primary_key/{tname}", loc, table=tname, columns=[cname])
        if uniq:
            self.add(f"unique/{tname}.{cons or cname}", loc, table=tname, name=cons, columns=[cname])
        if fk:
            ref, extra = fk
            self.add(f"foreign_key/{tname}.{cons or cname}", loc, table=tname, name=cons, columns=[cname], references=ref, **extra)

    def alter_table(self, toks, semi, idx):
        i = 2
        while i < len(toks) and uw(toks[i]) in ("ONLY", "IF", "EXISTS"):
            i += 1
        parts, i = self.name_at(toks, i)
        if not parts:
            return False
        tname = self.tables.get(parts[-1].lower(), parts[-1])
        loc = self.loc(toks, semi)
        ok = True
        for act in self.split_commas(toks[i:]):
            if not act or uw(act[0]) != "ADD":
                ok = False
                continue
            k = 1
            cname = None
            if uw(act[k]) == "CONSTRAINT" and len(act) > k + 1:
                cname, k = act[k + 1].val, k + 2
            w = uw(act[k]) if k < len(act) else None
            if w == "PRIMARY":
                cols, _ = self.col_list(act, k + 2)
                self.add(f"primary_key/{tname}", loc, table=tname, name=cname, columns=cols)
            elif w == "UNIQUE":
                cols, _ = self.col_list(act, k + 1 if uw(act[k + 1] if k + 1 < len(act) else None) != "KEY" else k + 2)
                self.add(f"unique/{tname}.{cname or ','.join(cols)}", loc, table=tname, name=cname, columns=cols)
            elif w == "FOREIGN":
                k += 2
                fname = cname
                if k < len(act) and is_ident(act[k]):
                    fname, k = act[k].val, k + 1
                cols, k = self.col_list(act, k)
                r = self.after_word(act, "REFERENCES", k)
                got = self.fk_tail(act, r) if r >= 0 else (None, k)
                (ref, extra) = got[0] if got[0] else (None, {})
                self.add(f"foreign_key/{tname}.{fname or ','.join(cols)}", loc, table=tname, name=fname, columns=cols,
                         references=ref, **extra)
            elif w == "CHECK":
                inner, _ = self.paren_group(act, k + 1)
                self.add(f"check/{tname}.{cname or '#alter'}", loc, table=tname, name=cname, expression=self.raw(inner) if inner else None)
            elif cname is None and w is not None and w not in ("INDEX", "KEY", "PARTITION", "FULLTEXT"):
                if w == "COLUMN":
                    k += 1
                if k < len(act) and is_ident(act[k]) and k + 1 < len(act):
                    self.column(tname, act[k:])
                else:
                    ok = False
            else:
                ok = False
        if not ok:
            self.unproc(idx, toks[0].line, (semi or toks[-1]).endline, f"ALTER TABLE {tname}（未対応の変更を含む）")
        return True

    def create_index(self, toks, semi, idx):
        unique = any(uw(t) == "UNIQUE" for t in toks[:4])
        i = self.after_word(toks, "INDEX") + 1
        if uw(toks[i]) in ("CONCURRENTLY",):
            i += 1
        if uw(toks[i]) == "IF":
            i += 3
        iparts, i = self.name_at(toks, i)
        if uw(toks[i] if i < len(toks) else None) != "ON":
            return False
        tparts, i = self.name_at(toks, i + 1)
        if uw(toks[i] if i < len(toks) else None) == "USING":
            i += 2
        cols, _ = self.col_list(toks, i)
        if not tparts or not iparts or not cols:
            return False
        tname = self.tables.get(tparts[-1].lower(), tparts[-1])
        self.add(f"index/{tname}.{iparts[-1]}", self.loc(toks, semi), table=tname, name=iparts[-1], columns=cols, unique=unique)
        return True

    def comment_on(self, toks, semi, idx):
        w = uw(toks[2]) if len(toks) > 2 else None
        if w not in ("TABLE", "COLUMN"):
            return False
        parts, i = self.name_at(toks, 3)
        k = self.after_word(toks, "IS", i)
        if not parts or k < 0 or k + 1 >= len(toks) or toks[k + 1].typ != "str":
            return False
        loc = self.loc(toks, semi)
        if w == "TABLE":
            self.comments.append((parts[-1], None, toks[k + 1].val, loc))
        elif len(parts) >= 2:
            self.comments.append((parts[-2], parts[-1], toks[k + 1].val, loc))
        else:
            return False
        return True

    def run(self):
        toks = lex(self.text)
        self.pending_checks = []
        for idx, (st, semi) in enumerate(split_statements(toks)):
            a, b = st[0].line, (semi or st[-1]).endline
            head = uw(st[0]) or st[0].val
            second = uw(st[1]) if len(st) > 1 else None
            obj = object_of(st)
            ok = False
            try:
                n_items = len(self.items)
                if obj == "TABLE":
                    ok = self.create_table(st, semi, idx)
                elif head == "ALTER" and second == "TABLE":
                    ok = self.alter_table(st, semi, idx)
                elif obj == "INDEX":
                    ok = self.create_index(st, semi, idx)
                elif head == "COMMENT" and second == "ON":
                    ok = self.comment_on(st, semi, idx)
                if ok:
                    for tname, cname, cons, expr, el in self.pending_checks:
                        self.add(f"check/{tname}.{cons or cname}", self.loc(el), table=tname, column=cname, name=cons, expression=expr)
                    self.pending_checks = []
            except (IndexError, ValueError):
                ok = False
                del self.items[n_items:]
                self.pending_checks = []
            if ok:
                continue
            if obj in PROC_OBJECTS:
                nm, _ = self.name_at(st, [i for i, t in enumerate(st) if uw(t) == obj][0] + 1)
                self.unproc(idx, a, b, f"CREATE {obj} {nm[-1] if nm else ''}（中身は読んでいない。業務ロジックが入っていることがある）".replace("  ", " "))
            elif obj == "VIEW":
                nm, _ = self.name_at(st, [i for i, t in enumerate(st) if uw(t) == "VIEW"][0] + 1)
                self.unproc(idx, a, b, f"CREATE VIEW {nm[-1] if nm else ''}（定義は読んでいない）".replace("  ", " "))
            elif head == "INSERT":
                self.unproc(idx, a, b, "INSERT（データ。読んでいない）", True)
            elif head in ("CREATE", "ALTER", "COMMENT"):
                nm = " ".join(x for x in (head, second) if x)
                self.unproc(idx, a, b, f"{nm}（未対応の書き方。読んでいない）")
            else:
                self.unproc(idx, a, b, f"{head}（未対応の文。読んでいない）", True)
        # COMMENT ON ...: attach to the table or column it names
        for tname, cname, text, loc in self.comments:
            t = self.tables.get(tname.lower(), tname)
            key = f"table/{t}" if cname is None else f"column/{t}.{cname}"
            hit = next((it for it in self.items if it["key"] == key), None)
            if hit is not None:
                hit["comment"] = text
                hit["comment_locator"] = loc
            else:
                self.add(f"comment/{t}" + (f".{cname}" if cname else ""), loc, table=t, column=cname, comment=text)
        # columns of a primary key are not null
        pks = {it["table"]: it["columns"] for it in self.items if it["key"].startswith("primary_key/")}
        for it in self.items:
            if it["key"].startswith("column/") and it["name"] in pks.get(it["table"], []):
                it["nullable"] = False
        unproc = [{"locator": line_loc(self.fname, u["a"], u["b"]), "reason": u["reason"]} for u in self.unprocessed]
        return self.items, unproc


def extract_ddl(path, rel):
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return DDL(text, path.name).run() + ({},)


# ---------------------------------------------------------------- Excel

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
BUILTIN_DATE = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def ln(tag):
    return tag.rsplit("}", 1)[-1]


def zread(z, name):
    try:
        return z.read(name)
    except KeyError:
        return None


def rels_of(z, part):
    """{rId: (type tail, target path inside the zip)} of a part."""
    d, b = posixpath.split(part)
    data = zread(z, f"{d}/_rels/{b}.rels")
    out = {}
    if data is None:
        return out
    for r in ET.fromstring(data):
        tgt = r.get("Target", "")
        tgt = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join(d, tgt))
        out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1], tgt)
    return out


def shared_strings(z):
    data = zread(z, "xl/sharedStrings.xml")
    out = []
    if data is None:
        return out
    for si in ET.fromstring(data):
        parts = []
        for ch in si:          # direct children only: phonetic runs (rPh) hold furigana, not the text
            if ln(ch.tag) == "t":
                parts.append(ch.text or "")
            elif ln(ch.tag) == "r":
                parts += [t.text or "" for t in ch if ln(t.tag) == "t"]
        out.append("".join(parts))
    return out


def date_styles(z):
    data = zread(z, "xl/styles.xml")
    if data is None:
        return set()
    root = ET.fromstring(data)
    custom = {}
    for nf in root.iter(NS_MAIN + "numFmt"):
        code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", nf.get("formatCode", ""))
        custom[int(nf.get("numFmtId"))] = bool(re.search(r"[ymdhs]", code, re.I))
    out = set()
    xfs = root.find(NS_MAIN + "cellXfs")
    for i, xf in enumerate(xfs if xfs is not None else []):
        fid = int(xf.get("numFmtId", "0"))
        if fid in BUILTIN_DATE or custom.get(fid):
            out.add(i)
    return out


def excel_date(v, date1904):
    try:
        f = float(v)
        base = dt.datetime(1904, 1, 1) if date1904 else dt.datetime(1899, 12, 30)
        d = base + dt.timedelta(days=f)
        if f < 1 and not date1904:
            return d.strftime("%H:%M:%S")
        return d.strftime("%Y-%m-%d") if f == int(f) else d.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError):
        return v


def parse_sheet(z, part, sst, dstyles, date1904):
    """Cells {(row, col): text}, text cells, formula count, merged ranges, hidden rows/cols, has validations."""
    cells, texts, merged = {}, set(), []
    formulas, hrows, hcols, validation = 0, [], [], False
    data = zread(z, part)
    if data is None:
        return None
    root = ET.fromstring(data)
    for el in root.iter():
        t = ln(el.tag)
        if t == "row" and el.get("hidden") in ("1", "true"):
            hrows.append(int(el.get("r", "0")))
        elif t == "col" and el.get("hidden") in ("1", "true"):
            hcols.append((int(el.get("min")), int(el.get("max"))))
        elif t == "mergeCell":
            merged.append(el.get("ref"))
        elif t == "dataValidations":
            validation = True
        elif t == "c":
            ref = el.get("r")
            if not ref or not CELL_RE.match(ref):
                continue
            r, c = split_addr(ref)
            ctype = el.get("t", "n")
            v = f = inl = None
            for ch in el:
                cn = ln(ch.tag)
                if cn == "v":
                    v = ch.text
                elif cn == "f":
                    f = ch
                elif cn == "is":
                    inl = "".join((x.text or "") for x in ch.iter() if ln(x.tag) == "t")
            if f is not None:
                formulas += 1
            if ctype == "s" and v is not None:
                try:
                    val = sst[int(v)]
                except (ValueError, IndexError):
                    val = ""
                is_text = True
            elif ctype == "inlineStr":
                val, is_text = inl or "", True
            elif ctype == "str":
                val, is_text = v or "", f is None
            elif ctype == "b":
                val, is_text = ("TRUE" if v == "1" else "FALSE") if v is not None else "", False
            elif ctype == "e":
                val, is_text = v or "", False
            else:
                val, is_text = v if v is not None else "", False
                if val and int(el.get("s", "0") or 0) in dstyles:
                    val = excel_date(val, date1904)
            if val != "":
                cells[(r, c)] = val
                if is_text and val.strip():
                    texts.add((r, c))
    return cells, texts, formulas, merged, hrows, hcols, validation


def find_blocks(cells, texts):
    """Header rows (>= 2 text cells, followed by a row with values) and the data under them."""
    rows = {}
    for (r, c) in cells:
        rows.setdefault(r, []).append(c)
    blocks, r_after = [], 0
    for r in sorted(rows):
        if r <= r_after:
            continue
        ntext = sum(1 for c in rows[r] if (r, c) in texts)
        if ntext >= 2 and (r + 1) in rows:
            end = r + 1
            while (end + 1) in rows:
                end += 1
            hdr = sorted(rows[r])
            cols = set(hdr)
            for rr in range(r + 1, end + 1):
                cols.update(rows[rr])
            blocks.append({"header_row": r, "header_cols": hdr, "end": end, "c1": min(cols), "c2": max(cols)})
            r_after = end
    return blocks


def tsv_clean(v):
    return v.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n").replace("\t", " ")


def safe_file(name, used):
    base = re.sub(r'[\\/:*?"<>|\[\]\x00-\x1f]', "_", name).strip() or "sheet"
    cand, n = base, 1
    while cand.lower() in used:
        n += 1
        cand = f"{base}_{n}"
    used.add(cand.lower())
    return cand + ".tsv"


def defined_name_loc(name, ref, sheet_names):
    m = re.match(r"^'?(.+?)'?!\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?$", ref)
    if m and m.group(1).replace("''", "'") in sheet_names:
        r1, c1 = int(m.group(3)), col_num(m.group(2))
        r2, c2 = (int(m.group(5)), col_num(m.group(4))) if m.group(4) else (r1, c1)
        return sheet_loc(m.group(1).replace("''", "'"), range_text(r1, c1, r2, c2))
    return f"定義名『{name}』"


def extract_xlsx(path, rel, prefix=""):
    try:
        z = zipfile.ZipFile(str(path))
    except zipfile.BadZipFile:
        raise ValueError("xlsx として読めない（暗号化または壊れている）")
    with z:
        wb_data = zread(z, "xl/workbook.xml")
        if wb_data is None:
            raise ValueError("xl/workbook.xml がない")
        wb = ET.fromstring(wb_data)
        rels = rels_of(z, "xl/workbook.xml")
        sst, dst = shared_strings(z), date_styles(z)
        date1904 = any(ln(e.tag) == "workbookPr" and e.get("date1904") in ("1", "true") for e in wb)
        sheets = []
        for sh in wb.iter(NS_MAIN + "sheet"):
            typ, tgt = rels.get(sh.get(NS_REL + "id"), ("", ""))
            sheets.append({"name": sh.get("name"), "state": sh.get("state", "visible"), "type": typ, "part": tgt})
        names = {s["name"] for s in sheets}
        items, unproc, tsvs, used = [], [], {}, set()
        for si, sh in enumerate(sheets):
            name = sh["name"]
            if sh["type"] != "worksheet":
                unproc.append({"locator": sheet_loc(name), "reason": f"{'グラフシート' if sh['type'] == 'chartsheet' else sh['type'] or '種類不明のシート'}（内容は読んでいない）"})
                items.append({"key": f"{prefix}sheet/{name}", "locator": sheet_loc(name), "name": name, "hidden": sh["state"] != "visible"})
                continue
            parsed = parse_sheet(z, sh["part"], sst, dst, date1904)
            if parsed is None:
                unproc.append({"locator": sheet_loc(name), "reason": f"シートの本体 {sh['part']} が見つからない"})
                continue
            cells, texts, nform, merged, hrows, hcols, validation = parsed
            sitem = {"key": f"{prefix}sheet/{name}", "locator": sheet_loc(name), "name": name, "hidden": sh["state"] != "visible"}
            if sh["state"] == "veryHidden":
                sitem["state"] = "veryHidden"
            if cells:
                r1, r2 = min(r for r, _ in cells), max(r for r, _ in cells)
                c1, c2 = min(c for _, c in cells), max(c for _, c in cells)
                sitem["used_range"] = range_text(r1, c1, r2, c2)
                sitem["locator"] = sheet_loc(name, sitem["used_range"])
            else:
                sitem["used_range"] = None
            sitem["cells"] = len(cells)
            sitem["formula_cells"] = nform
            if hrows:
                sitem["hidden_rows"] = sorted(hrows)
            if hcols:
                sitem["hidden_columns"] = [col_letters(a) if a == b else f"{col_letters(a)}:{col_letters(b)}" for a, b in hcols]
            fname = safe_file(prefix.rstrip(":") + "_" + name if prefix else name, used)
            sitem["tsv"] = fname
            items.append(sitem)
            # TSV dump (cached values), capped
            keep = {k: v for k, v in cells.items() if k[0] <= MAX_ROWS and k[1] <= MAX_COLS}
            lines = []
            if keep:
                cmax = max(c for _, c in keep)
                lines.append("\t" + "\t".join(col_letters(c) for c in range(1, cmax + 1)))
                for r in sorted({r for r, _ in keep}):
                    lines.append(str(r) + "\t" + "\t".join(tsv_clean(keep.get((r, c), "")) for c in range(1, cmax + 1)))
            tsvs[fname] = "\n".join(lines) + ("\n" if lines else "")
            if cells and r2 > MAX_ROWS:
                unproc.append({"locator": sheet_loc(name, range_text(MAX_ROWS + 1, 1, r2, min(c2, MAX_COLS) if c2 > MAX_COLS else c2)),
                               "reason": f"TSV に出していない（{MAX_ROWS}行が上限）"})
            if cells and c2 > MAX_COLS:
                unproc.append({"locator": sheet_loc(name, range_text(1, MAX_COLS + 1, min(r2, MAX_ROWS), c2)),
                               "reason": f"TSV に出していない（{MAX_COLS}列が上限）"})
            for b in find_blocks(cells, texts):
                hr = b["header_row"]
                items.append({"key": f"{prefix}header/{name}/{hr}", "locator": sheet_loc(name, range_text(hr, min(b["header_cols"]), hr, max(b["header_cols"]))),
                              "sheet": name, "cells": [{"address": f"{col_letters(c)}{hr}", "text": cells[(hr, c)]} for c in b["header_cols"]]})
                items.append({"key": f"{prefix}data/{name}/{hr}", "locator": sheet_loc(name, range_text(hr + 1, b["c1"], b["end"], b["c2"])),
                              "sheet": name, "header_row": hr, "rows": b["end"] - hr})
            for ref in merged:
                m = re.match(r"^\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?$", ref or "")
                if m:
                    items.append({"key": f"{prefix}merged/{name}/{ref}", "locator": sheet_loc(name, ref), "sheet": name, "range": ref})
            # parts the extract does not read
            srels = rels_of(z, sh["part"])
            seen = set()
            for typ, tgt in srels.values():
                if typ == "drawing" and "drawing" not in seen:
                    seen.add("drawing")
                    dd = zread(z, tgt)
                    kinds = {"pic": 0, "graphicFrame": 0, "sp": 0}
                    if dd:
                        for e in ET.fromstring(dd).iter():
                            if ln(e.tag) in kinds:
                                kinds[ln(e.tag)] += 1
                    unproc.append({"locator": sheet_loc(name), "reason": f"図形{kinds['sp']}・グラフ/図表{kinds['graphicFrame']}・画像{kinds['pic']}（drawing。内容は読んでいない）"})
                elif typ == "comments" and "comments" not in seen:
                    seen.add("comments")
                    unproc.append({"locator": sheet_loc(name), "reason": "コメント（メモ）あり（内容は読んでいない）"})
                elif typ == "pivotTable" and "pivot" not in seen:
                    seen.add("pivot")
                    unproc.append({"locator": sheet_loc(name), "reason": "ピボットテーブルあり（内容は読んでいない）"})
            if validation:
                unproc.append({"locator": sheet_loc(name), "reason": "入力規則（プルダウンなど）あり（内容は読んでいない）"})
        # defined names
        for dn in wb.iter(NS_MAIN + "definedName"):
            nm, ref = dn.get("name"), (dn.text or "").strip()
            if nm == "_xlnm._FilterDatabase":
                continue
            local = dn.get("localSheetId")
            scope = sheets[int(local)]["name"] if local is not None and local.isdigit() and int(local) < len(sheets) else None
            items.append({"key": f"{prefix}defined_name/{(scope + '!') if scope else ''}{nm}", "locator": defined_name_loc(nm, ref, names),
                          "name": nm, "scope": scope, "refers_to": ref})
        for it in items:
            if it.get("scope", 0) is None:
                del it["scope"]
        packed = set(z.namelist())
        if "xl/vbaProject.bin" in packed:
            unproc.append({"locator": "vbaProject.bin", "reason": "マクロ（vbaProject.bin）の中身は読んでいない"})
        if any(n.startswith("xl/externalLinks/") for n in packed):
            unproc.append({"locator": "externalLinks", "reason": "ほかのブックへのリンクあり（内容は読んでいない）"})
    return items, unproc, tsvs


# ---------------------------------------------------------------- comparison with the previous extract

LOC_FILE_RE = re.compile(r"(?P<f>[^\s:：『』!]+?)[:：](?P<a>\d+)(?:\s*[-–〜~]\s*(?P<b>\d+))?")
LOC_SHEET_RE = re.compile(r"シート『(?P<s>.+?)』(?:!\$?(?P<c1>[A-Z]+)\$?(?P<r1>\d+)(?::\$?(?P<c2>[A-Z]+)\$?(?P<r2>\d+))?)?")


def parse_locator(loc):
    """A locator in the evidence style as a region: ('lines', file, a, b), ('cells', sheet, r1, c1, r2, c2 or None) or None."""
    loc = str(loc or "").strip()
    m = LOC_SHEET_RE.search(loc)
    if m:
        if not m.group("c1"):
            return ("cells", m.group("s"), None)
        r1, c1 = int(m.group("r1")), col_num(m.group("c1"))
        r2, c2 = (int(m.group("r2")), col_num(m.group("c2"))) if m.group("c2") else (r1, c1)
        return ("cells", m.group("s"), (min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)))
    m = LOC_FILE_RE.search(loc)
    if m:
        a = int(m.group("a"))
        b = int(m.group("b") or a)
        return ("lines", posixpath.basename(m.group("f").replace("\\", "/")), min(a, b), max(a, b))
    return None


def regions_overlap(a, b):
    if a is None or b is None:
        return False
    if a[0] != b[0] or a[1] != b[1]:
        return False
    if a[0] == "lines":
        return a[2] <= b[3] and b[2] <= a[3]
    if a[2] is None or b[2] is None:
        return True
    (ar1, ac1, ar2, ac2), (br1, bc1, br2, bc2) = a[2], b[2]
    return ar1 <= br2 and br1 <= ar2 and ac1 <= bc2 and bc1 <= ac2


def ktype(key):
    return key.split("/", 1)[0].split("::")[-1]


def read_tsv_cells(text):
    cells, letters = {}, []
    for i, line in enumerate(text.split("\n")):
        if not line:
            continue
        parts = line.split("\t")
        if i == 0:
            letters = parts[1:]
            continue
        for c, v in zip(letters, parts[1:]):
            if v != "":
                cells[(int(parts[0]), col_num(c))] = v
    return cells


def cell_diff(old_text, new_text):
    old, new = read_tsv_cells(old_text), read_tsv_cells(new_text)
    return sorted((k for k in set(old) | set(new) if old.get(k) != new.get(k)))


def compress_cells(name, cells):
    out, i = [], 0
    while i < len(cells):
        r, c = cells[i]
        j = i
        while j + 1 < len(cells) and cells[j + 1][0] == r and cells[j + 1][1] == cells[j][1] + 1:
            j += 1
        out.append(sheet_loc(name, range_text(r, c, r, cells[j][1])))
        i = j + 1
    return out


def compare(old, new, old_tsvs, new_tsvs, evidence):
    """The change set between two extracts and the evidence records to read again."""
    oi = {it["key"]: it for it in old.get("items") or []}
    ni = {it["key"]: it for it in new["items"]}
    skip_loc = ("key", "locator")
    ch = {"added": [], "removed": [], "changed": [], "moved": []}
    for k in sorted(ni):
        if k not in oi:
            ch["added"].append({"key": k, "locator": ni[k]["locator"]})
    for k in sorted(oi):
        if k not in ni:
            ch["removed"].append({"key": k, "locator": oi[k]["locator"]})
        else:
            fields = sorted(f for f in set(oi[k]) | set(ni[k]) if f not in skip_loc and oi[k].get(f) != ni[k].get(f))
            if fields:
                ch["changed"].append({"key": k, "old_locator": oi[k]["locator"], "new_locator": ni[k]["locator"], "fields": fields})
            elif oi[k]["locator"] != ni[k]["locator"]:
                ch["moved"].append({"key": k, "old_locator": oi[k]["locator"], "new_locator": ni[k]["locator"]})
    # cell level changes of spreadsheets (old TSV vs new TSV)
    cell_changes, diffed = [], set()
    for k, it in oi.items():
        if ktype(k) == "sheet" and it.get("tsv") and k in ni and it["tsv"] in old_tsvs and ni[k].get("tsv") in new_tsvs:
            diffed.add(it["name"])
            cc = cell_diff(old_tsvs[it["tsv"]], new_tsvs[ni[k]["tsv"]])
            cell_changes += compress_cells(it["name"], cc)
    capped = len(cell_changes) > MAX_CELL_CHANGES
    ch["cell_changes"] = cell_changes[:MAX_CELL_CHANGES]
    if capped:
        ch["cell_changes_omitted"] = len(cell_changes) - MAX_CELL_CHANGES
    # evidence to read again: regions of what changed or went away
    regions = []   # (region, reason, item key, names that cite it by name)
    for kind, label in (("removed", "削除"), ("changed", "変更"), ("moved", "位置が変わった")):
        for e in ch[kind]:
            k = e["key"]
            loc = e.get("old_locator") or e["locator"]
            if kind == "changed" and ktype(k) in ("sheet", "data") and oi[k].get("name", oi[k].get("sheet")) in diffed:
                continue    # the cell diff says what changed there
            if kind == "changed" and ktype(k) == "sheet":
                continue
            regions.append((parse_locator(loc), label, k, oi.get(k, {})))
            if kind == "changed" and oi[k].get("comment_locator"):
                regions.append((parse_locator(oi[k]["comment_locator"]), label, k, oi[k]))
            if kind != "changed" and ktype(k) == "sheet":
                regions.append((("cells", oi[k]["name"], None), label, k, oi[k]))
    for c in cell_changes:
        regions.append((parse_locator(c), "値が変わった", "cell", {}))
    reread = []
    for ev in evidence:
        loc = ev.get("locator")
        er = parse_locator(loc)
        sloc = str(loc or "").strip()
        for region, label, k, it in regions:
            hit = regions_overlap(er, region)
            if not hit and ktype(k) in ("table", "column") and sloc and it:
                names = {it.get("name")} if ktype(k) == "table" else {f"{it.get('table')}.{it.get('name')}"}
                hit = sloc in names
            if hit:
                reread.append({"id": ev.get("id"), "locator": loc, "reason": label, "item": k})
                break
    ch["reread_evidence"] = reread
    return ch


# ---------------------------------------------------------------- driver

def load_yaml(p, strict=False):
    """Parse a YAML file with check_intake's loader, which notices a key written twice."""
    with p.open(encoding="utf-8") as fh:
        data, dups = ci.load_unique(fh)
    for key, line in dups:
        msg = f"{p}: キー「{key}」が重複している（{line} 行目）。check_intake.py で確かめて直す"
        if strict:
            sys.exit(msg)
        print(f"WARN  {msg}")
    return data


def load_evidence(root, sid):
    p = root / "evidence" / f"{sid}.yaml"
    if not p.exists():
        return []
    try:
        data = load_yaml(p)
    except (yaml.YAMLError, OSError):
        return []
    return [r for r in (data or []) if isinstance(r, dict)] if isinstance(data, list) else []


def wanted(s):
    if s.get("kind") in ("schema", "spreadsheet"):
        return True
    p = str(s.get("path") or "").lower()
    return Path(p).suffix in DDL_EXT | XLSX_EXT


def process_source(root, project, s, out):
    sid = s["id"]
    found = ci.source_files(project, s)
    if found is None:
        out(f"{sid}: ローカルのファイルがない（{s.get('path')}）。手で読む")
        return "unsupported"
    files, missing = found
    if missing:
        out(f"{sid}: 資料ファイル {missing} が見つからない")
        return "error"
    ok = [(rel, p) for rel, p in files if p.suffix.lower() in DDL_EXT | XLSX_EXT]
    other = [(rel, p) for rel, p in files if (rel, p) not in ok]
    if not ok:
        exts = ", ".join(sorted({p.suffix.lower() or "(拡張子なし)" for _, p in files})) or "-"
        out(f"{sid}: 未対応の形式（{exts}）。手で読む（対応は .sql .ddl .xlsx .xlsm）")
        return "unsupported"
    multi = len(ok) > 1
    items, unproc, tsvs, fmts, fileinfo = [], [], {}, set(), []
    for rel, p in ok:
        prefix = f"{p.name}::" if multi else ""
        try:
            if p.suffix.lower() in DDL_EXT:
                its, up, _ = extract_ddl(p, rel)
                fmt = "ddl"
                if multi:
                    for it in its:
                        it["key"] = prefix + it["key"]
            else:
                its, up, ts = extract_xlsx(p, rel, prefix)
                tsvs.update(ts)
                fmt = "spreadsheet"
        except (ValueError, ET.ParseError, zipfile.BadZipFile) as e:
            out(f"{sid}: {rel} が読めない: {short(e, 100)}")
            return "error"
        if multi:
            for it in its:
                it["file"] = rel
            for u in up:
                u["file"] = rel
        items += its
        unproc += up
        fmts.add(fmt)
        fileinfo.append({"file": rel, "sha256": ci.file_hash(p), "format": fmt})
    for rel, p in other:
        unproc.append({"locator": p.name, "reason": f"対象外の形式（{p.suffix or '拡張子なし'}）。手で読む", **({"file": rel} if multi else {})})
    doc = {"source": sid}
    if multi:
        doc["files"] = fileinfo
        doc["sha256"] = hashlib.sha256("".join(f"{f['file']}\0{f['sha256']}\n" for f in fileinfo).encode("utf-8")).hexdigest()
    else:
        doc["file"] = fileinfo[0]["file"]
        doc["sha256"] = fileinfo[0]["sha256"]
    if s.get("dated") is not None:
        doc["dated"] = str(s["dated"])
    doc["extractor"] = f"extract.py {VERSION}"
    doc["format"] = fmts.pop() if len(fmts) == 1 else "mixed"
    doc["items"] = items
    doc["unprocessed"] = unproc
    dd = root / "sources" / "derived" / sid
    ep = dd / "extract.yaml"
    old = None
    if ep.exists():
        try:
            old = load_yaml(ep)
        except (yaml.YAMLError, OSError):
            old = None
        if not isinstance(old, dict):
            old = None
    n_items = len(items)
    if old and old.get("sha256") == doc["sha256"]:
        out(f"{sid}: 変更なし（{n_items} 項目。extract.yaml はそのまま）")
        return "same"
    old_tsvs = {}
    if old:
        for it in old.get("items") or []:
            if it.get("tsv") and (dd / it["tsv"]).exists():
                old_tsvs[it["tsv"]] = (dd / it["tsv"]).read_text(encoding="utf-8")
    dd.mkdir(parents=True, exist_ok=True)
    if old:
        for it in old.get("items") or []:
            t = it.get("tsv")
            if t and t not in tsvs and (dd / t).exists():
                (dd / t).unlink()
    for fn, text in tsvs.items():
        with open(dd / fn, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    dump_yaml(ep, doc, "# extract.py: mechanical extract. Do not edit; rerun extract.py instead.")
    n_unproc = len(unproc)
    if not old:
        out(f"{sid}: 抽出した（{n_items} 項目、未処理 {n_unproc} 件）→ {ep}")
        for u in unproc:
            out(f"  未処理 {u['locator']}: {u['reason']}")
        return "new"
    ch = compare(old, doc, old_tsvs, tsvs, load_evidence(root, sid))
    changes = {"source": sid, "file": doc.get("file"), "old_sha256": old.get("sha256"), "new_sha256": doc["sha256"], **ch}
    if not multi:
        changes["file"] = doc["file"]
    else:
        del changes["file"]
    dump_yaml(dd / "changes.yaml", changes, "# extract.py: what changed since the previous extract. Rewritten on every change.")
    out(f"{sid}: 変更あり（{str(old.get('sha256'))[:8]} → {doc['sha256'][:8]}）"
        f" 追加 {len(ch['added'])} / 削除 {len(ch['removed'])} / 変更 {len(ch['changed'])} / 位置のみ移動 {len(ch['moved'])}"
        + (f" / 値の変わったセル {len(ch['cell_changes']) + ch.get('cell_changes_omitted', 0)}" if ch["cell_changes"] else ""))
    for label, lst in (("追加", ch["added"]), ("削除", ch["removed"]), ("変更", ch["changed"]), ("移動", ch["moved"])):
        for e in lst[:20]:
            out(f"  {label}: {e['key']}（{e.get('new_locator') or e.get('locator')}）" + (f" {', '.join(e['fields'])}" if e.get("fields") else ""))
        if len(lst) > 20:
            out(f"  {label}: ほか {len(lst) - 20} 件（changes.yaml）")
    if ch["reread_evidence"]:
        out(f"  読み直す根拠 {len(ch['reread_evidence'])} 件:")
        for r in ch["reread_evidence"]:
            out(f"    {r['id']}（{r['locator']}）← {r['reason']}: {r['item']}")
    else:
        out("  読み直す根拠: なし（変わった箇所を指す根拠の記録はない）。未処理の範囲に変更がないかは自分で見る")
    return "changed"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="sumidashi")
    ap.add_argument("ids", nargs="*", help="source IDs (default: every DDL and spreadsheet source)")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except AttributeError:
        pass
    root = Path(args.root)
    idx = root / "sources" / "index.yaml"
    if not idx.exists():
        sys.exit(f"{idx} がない")
    data = load_yaml(idx, strict=True)
    sources = {s["id"]: s for s in (data or []) if isinstance(s, dict) and isinstance(s.get("id"), str)}
    project = ci.project_root(root)
    code = 0
    if args.ids:
        todo = []
        for i in args.ids:
            if i not in sources:
                print(f"{i}: sources/index.yaml にない")
                code = 1
            else:
                todo.append(sources[i])
    else:
        todo = [s for s in sources.values() if s.get("status") != "skipped" and wanted(s)]
        if not todo:
            print("対象の資料（DDL・Excel）がない")
    counts = {}
    for s in todo:
        r = process_source(root, project, s, print)
        counts[r] = counts.get(r, 0) + 1
        if r == "error" or (r == "unsupported" and args.ids):
            code = 1
    print("抽出: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) if counts else "抽出なし")
    sys.exit(code)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:   # one diagnostic line instead of a traceback
        where = traceback.extract_tb(e.__traceback__)[-1]
        print(f"ERROR -: 想定外の入力で抽出が止まった（{type(e).__name__}: {short(e, 120)}、extract.py {where.lineno} 行）。"
              "その資料は手で読み、不具合として報告する")
        sys.exit(1)
