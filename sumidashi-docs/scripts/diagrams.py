#!/usr/bin/env python3
"""SVG diagrams for the sumidashi site.

Every diagram is drawn here, at build time, as static SVG with a deterministic layout:
no JavaScript is needed to see it, text stays searchable and printable, and the same
model always gives the same picture. Styling comes from DIAGRAM_CSS (classes only), so
the light and dark themes and a saved SVG file all look right.

Diagrams:
  svg_er        conceptual ER diagram, entity boxes with attributes, crow's-foot ends
  svg_graph     boxes and labelled arrows (context map, ontology, event flow)
  svg_swimlane  business flow with vertical lanes and orthogonal arrows
  svg_context   system context: actors, the system, external systems
  svg_states    state transitions of one entity
  svg_trace     problems -> goals -> flows -> functions -> entities
"""
import bisect
import heapq
import html
import re
from collections import defaultdict

# ----------------------------------------------------------------------------- text

NARROW = set("iljI.,:;!|'`()[]{} ")
NO_LINE_START = set("、。，．）」』】〉》ー・：；？！ぁぃぅぇぉっゃゅょァィゥェォッャュョ")


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def num(v):
    s = f"{v:.1f}"
    if s.endswith(".0"):
        s = s[:-2]
    return "0" if s == "-0" else s


def char_w(ch, size):
    o = ord(ch)
    if o < 0x1100:
        if ch in NARROW:
            return size * 0.32
        return size * (0.64 if (ch.isupper() or ch.isdigit()) else 0.56)
    if 0xFF61 <= o <= 0xFF9F:
        return size * 0.5
    return size


def text_width(s, size):
    return sum(char_w(c, size) for c in str(s or ""))


def wrap(s, max_w, size, max_lines=3):
    """Greedy wrap for Japanese: break anywhere except inside ASCII words and before 、。）."""
    tokens = re.findall(r"[A-Za-z0-9_\-./:#]+|.", str(s or ""))
    lines, cur, cur_w = [], "", 0.0
    for t in tokens:
        w = text_width(t, size)
        if cur and cur_w + w > max_w and t[0] not in NO_LINE_START:
            lines.append(cur)
            cur, cur_w = "", 0.0
            if t == " ":
                continue
        cur += t
        cur_w += w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and text_width(last + "…", size) > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines or [""]


def text(lines, x, y, size, cls="", anchor="middle", lh=None, weight=None):
    """Multi-line text. y is the baseline of the first line."""
    lh = lh or round(size * 1.4)
    attrs = f' font-weight="{weight}"' if weight else ""
    out = [f'<text class="{cls}" x="{num(x)}" y="{num(y)}" font-size="{size}" text-anchor="{anchor}"{attrs}>']
    for i, ln in enumerate(lines):
        dy = f' dy="{lh}"' if i else ""
        out.append(f'<tspan x="{num(x)}"{dy}>{esc(ln)}</tspan>')
    out.append("</text>")
    return "".join(out)


def text_centered(lines, cx, cy, size, cls="", lh=None, weight=None):
    lh = lh or round(size * 1.4)
    first = cy - (len(lines) - 1) * lh / 2 + size * 0.36
    return text(lines, cx, first, size, cls, "middle", lh, weight)


def label_box(lines, cx, cy, size=12, cls="dg-elabel"):
    lh = round(size * 1.35)
    w = max(text_width(ln, size) for ln in lines) + 10
    h = len(lines) * lh + 4
    return (f'<g class="{cls}"><rect x="{num(cx - w / 2)}" y="{num(cy - h / 2)}" width="{num(w)}" height="{num(h)}" rx="3"/>'
            + text_centered(lines, cx, cy, size, "dg-elabel-t", lh) + "</g>")


def svg_open(w, h, cls, title):
    return (f'<svg class="dg {cls}" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(w)} {num(h)}" '
            f'width="{num(w)}" height="{num(h)}" role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>')


def tooltip(*parts):
    return "<title>" + esc("\n".join(p for p in parts if p)) + "</title>"


# ----------------------------------------------------------------------------- paths

def curve(pts, horizontal):
    """Smooth path through points with tangents along the main direction (like a layered drawing)."""
    d = f"M{num(pts[0][0])},{num(pts[0][1])}"
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if horizontal:
            m = (x1 + x2) / 2
            d += f" C{num(m)},{num(y1)} {num(m)},{num(y2)} {num(x2)},{num(y2)}"
        else:
            m = (y1 + y2) / 2
            d += f" C{num(x1)},{num(m)} {num(x2)},{num(m)} {num(x2)},{num(y2)}"
    return d


def ortho(pts, r=7):
    """Orthogonal polyline with rounded corners."""
    clean = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - clean[-1][0]) > 0.01 or abs(p[1] - clean[-1][1]) > 0.01:
            clean.append(p)
    pts = clean
    d = f"M{num(pts[0][0])},{num(pts[0][1])}"
    for i in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
        l1 = abs(x1 - x0) + abs(y1 - y0)
        l2 = abs(x2 - x1) + abs(y2 - y1)
        rr = min(r, l1 / 2, l2 / 2)
        ax = x1 - (x1 - x0) / l1 * rr if l1 else x1
        ay = y1 - (y1 - y0) / l1 * rr if l1 else y1
        bx = x1 + (x2 - x1) / l2 * rr if l2 else x1
        by = y1 + (y2 - y1) / l2 * rr if l2 else y1
        d += f" L{num(ax)},{num(ay)} Q{num(x1)},{num(y1)} {num(bx)},{num(by)}"
    d += f" L{num(pts[-1][0])},{num(pts[-1][1])}"
    return d


# ----------------------------------------------------------------------------- layered layout

def _pava(targets, weights):
    """Isotonic regression (pool adjacent violators): nondecreasing fit minimising weighted squares."""
    blocks = []
    for t, w in zip(targets, weights):
        blocks.append([w, w * t, 1])
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][0] > blocks[-1][1] / blocks[-1][0]:
            w2, s2, c2 = blocks.pop()
            blocks[-1][0] += w2
            blocks[-1][1] += s2
            blocks[-1][2] += c2
    out = []
    for w, s, c in blocks:
        out += [s / w] * c
    return out


class Layered:
    """Sugiyama-style layered layout: cycle breaking, longest-path ranks, label nodes,
    barycenter crossing reduction with transposition, and order-preserving optimal
    placement (isotonic regression). Deterministic for a given input order."""

    def __init__(self, direction="TB", node_sep=36, rank_sep=48, edge_sep=16, margin=20, ortho=False, end_clear=16, track_sep=9):
        self.dir, self.node_sep, self.rank_sep, self.edge_sep, self.margin = direction, node_sep, rank_sep, edge_sep, margin
        # ortho: right-angled routes; each horizontal run gets its own track in the gap between two ranks,
        # and runs keep `end_clear` away from the boxes so arrowheads and crow's feet sit on a straight part
        self.ortho, self.end_clear, self.track_sep = ortho, end_clear, track_sep
        self.nodes, self.edges = {}, []

    def add_node(self, nid, w, h):
        self.nodes[nid] = (w, h)

    def add_edge(self, eid, src, dst, label=None):
        self.edges.append({"id": eid, "src": src, "dst": dst, "label": label})

    def _few_bends(self, oe, chains, rank, x, nsize, real, label_node, port_out, port_in):
        """x of the vertical runs of each edge, with as few bends as the drawing allows:
        a straight line when the ports can line up, else one step (the run below the source
        or above the target), else the path through the layout's own dummy nodes."""
        boxes = defaultdict(list)
        for n in real:
            boxes[rank[n]].append((x[n] - nsize[n][0] / 2 - 8, x[n] + nsize[n][0] / 2 + 8))
        n_out, n_in = defaultdict(int), defaultdict(int)
        for _, a, b, _, _ in oe:
            n_out[a] += 1
            n_in[b] += 1
        lab_w = {eid: nsize[d][0] for eid, d in label_node.items()}
        # what each edge occupies on the ranks it crosses: vertical lines and its label box
        occ = {}

        def place(eid, xs):
            ch = chains[eid]
            items = []
            for i, d in enumerate(ch[1:-1], start=1):
                r = rank[d]
                if label_node.get(eid) == d:
                    w = lab_w[eid] / 2
                    items.append((r, "l", xs[i] - w, xs[i] + w))
                else:
                    items.append((r, "v", xs[i], xs[i]))
            return items

        for eid, a, b, _, _ in oe:
            ch = chains[eid]
            occ[eid] = place(eid, [port_out[eid]] + [x[d] for d in ch[1:-1]] + [port_in[eid]])

        def clear(eid, items):
            for r, kind, lo, hi in items:
                if any(lo - 4 < b2 and a2 < hi + 4 for a2, b2 in boxes[r]):
                    return False
                for e2, its in occ.items():
                    if e2 == eid:
                        continue
                    for r2, k2, lo2, hi2 in its:
                        if r2 != r:
                            continue
                        gap = 6 if (kind == "v" and k2 == "v") else 4
                        if lo - gap < hi2 and lo2 < hi + gap:
                            return False
            return True

        out = {}
        order = sorted(oe, key=lambda t: (rank[t[2]] - rank[t[1]], t[0]))
        for eid, a, b, _, _ in order:
            ch = chains[eid]
            mids = len(ch) - 2
            po, pi = port_out[eid], port_in[eid]
            cands = []
            if mids >= 0:
                wa, wb = nsize[a][0] * 0.35, nsize[b][0] * 0.35
                lo_o, hi_o = (x[a] - wa, x[a] + wa) if n_out[a] == 1 else (po, po)
                lo_i, hi_i = (x[b] - wb, x[b] + wb) if n_in[b] == 1 else (pi, pi)
                lo, hi = max(lo_o, lo_i), min(hi_o, hi_i)
                if lo <= hi + 0.01:
                    want = (po + pi) / 2 if (n_out[a] == 1 and n_in[b] == 1) else (po if n_out[a] > 1 else pi)
                    sx = min(max(want, lo), hi)
                    cands.append([sx] * (mids + 2))
                steps = [[po] + [pi] * (mids + 1), [po] * (mids + 1) + [pi]]
                if n_out[a] > n_in[b]:
                    cands += steps
                else:
                    cands += steps[::-1]
                # blocked both ways: one vertical run between two steps, at one of the dummies' x
                for xd in sorted({x[d] for d in ch[1:-1]}, key=lambda v: abs(v - (po + pi) / 2)):
                    cands.append([po] + [xd] * mids + [pi])
            chosen = None
            for xs in cands:
                its = place(eid, xs)
                if clear(eid, its):
                    chosen = xs
                    occ[eid] = its
                    break
            out[eid] = chosen or ([po] + [x[d] for d in ch[1:-1]] + [pi])
        return out

    def run(self):
        H = self.dir == "LR"
        size = {n: ((h, w) if H else (w, h)) for n, (w, h) in self.nodes.items()}
        idx = {n: i for i, n in enumerate(self.nodes)}
        edges = [e for e in self.edges if e["src"] in size and e["dst"] in size and e["src"] != e["dst"]]
        out_e, indeg0 = defaultdict(list), defaultdict(int)
        for e in edges:
            out_e[e["src"]].append(e)
            indeg0[e["dst"]] += 1

        # 1. break cycles (reverse back edges found by DFS from sources first)
        state, rev = {}, set()

        def dfs(u):
            state[u] = 1
            for e in out_e[u]:
                v = e["dst"]
                if state.get(v) == 1:
                    rev.add(e["id"])
                elif v not in state:
                    dfs(v)
            state[u] = 2

        for n in sorted(size, key=lambda n: (indeg0[n] > 0, idx[n])):
            if n not in state:
                dfs(n)
        oe = []
        for e in edges:
            a, b = (e["dst"], e["src"]) if e["id"] in rev else (e["src"], e["dst"])
            lab = e["label"]
            if lab and H:
                lab = (lab[1], lab[0])
            oe.append((e["id"], a, b, 2 if lab else 1, lab))

        # 2. ranks: longest path, then pull sources down next to their successors
        preds, succs = defaultdict(list), defaultdict(list)
        for _, a, b, ml, _ in oe:
            preds[b].append((a, ml))
            succs[a].append((b, ml))
        indeg = {n: len(preds[n]) for n in size}
        heap = [(idx[n], n) for n in size if indeg[n] == 0]
        heapq.heapify(heap)
        topo = []
        while heap:
            _, u = heapq.heappop(heap)
            topo.append(u)
            for v, _ in succs[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    heapq.heappush(heap, (idx[v], v))
        rank = {}
        for u in topo:
            rank[u] = max((rank[p] + ml for p, ml in preds[u]), default=0)
        for u in reversed(topo):
            if not preds[u] and succs[u]:
                rank[u] = min(rank[v] - ml for v, ml in succs[u])
        lo = min(rank.values(), default=0)
        for n in rank:
            rank[n] -= lo

        # 3. dummy nodes for long edges; the middle one of a labelled edge carries the label
        nsize, real = dict(size), set(size)
        chains, label_node = {}, {}
        for eid, a, b, ml, lab in oe:
            ch, r0, r1 = [a], rank[a], rank[b]
            mid = (r0 + r1) // 2
            for r in range(r0 + 1, r1):
                d = f"~{eid}~{r}"
                if lab and r == mid:
                    nsize[d] = lab
                    label_node[eid] = d
                else:
                    nsize[d] = (0, 0)
                rank[d] = r
                ch.append(d)
            ch.append(b)
            chains[eid] = ch
        lblset = set(label_node.values())
        up, down = defaultdict(list), defaultdict(list)
        for ch in chains.values():
            for u, v in zip(ch, ch[1:]):
                down[u].append(v)
                up[v].append(u)
        maxr = max(rank.values(), default=0)

        # 4. initial order by DFS
        layers = [[] for _ in range(maxr + 1)]
        seen = set()

        def visit(u):
            if u in seen:
                return
            seen.add(u)
            layers[rank[u]].append(u)
            for v in down[u]:
                visit(v)

        for u in sorted(real, key=lambda n: (rank[n], idx[n])):
            visit(u)

        # 5. crossing reduction
        def cross(L1, L2):
            p2 = {n: i for i, n in enumerate(L2)}
            es = sorted((i, p2[v]) for i, u in enumerate(L1) for v in down[u] if v in p2)
            c = 0
            for i in range(len(es)):
                for j in range(i + 1, len(es)):
                    if es[i][0] != es[j][0] and es[j][1] < es[i][1]:
                        c += 1
            return c

        def total(ls):
            return sum(cross(ls[r], ls[r + 1]) for r in range(maxr))

        def transpose(ls):
            for _ in range(3):
                changed = False
                for r in range(maxr + 1):
                    pu = {n: i for i, n in enumerate(ls[r - 1])} if r > 0 else {}
                    pd = {n: i for i, n in enumerate(ls[r + 1])} if r < maxr else {}

                    def pc(u, v):
                        c = sum(1 for a in up[u] for b in up[v] if a in pu and b in pu and pu[a] > pu[b])
                        return c + sum(1 for a in down[u] for b in down[v] if a in pd and b in pd and pd[a] > pd[b])

                    L = ls[r]
                    for i in range(len(L) - 1):
                        if pc(L[i + 1], L[i]) < pc(L[i], L[i + 1]):
                            L[i], L[i + 1] = L[i + 1], L[i]
                            changed = True
                if not changed:
                    break

        best, best_c = [L[:] for L in layers], total(layers)
        for it in range(24):
            if best_c == 0:
                break
            downward = it % 2 == 0
            rs = range(1, maxr + 1) if downward else range(maxr - 1, -1, -1)
            for r in rs:
                ref = layers[r - 1] if downward else layers[r + 1]
                pos = {n: i / max(1, len(ref) - 1) for i, n in enumerate(ref)}
                nb = up if downward else down
                L = layers[r]

                def key(item, L=L, pos=pos, nb=nb):
                    i, n = item
                    ps = [pos[m] for m in nb[n] if m in pos]
                    return (sum(ps) / len(ps) if ps else i / max(1, len(L) - 1), i)

                layers[r] = [n for _, n in sorted(enumerate(L), key=key)]
            transpose(layers)
            c = total(layers)
            if c < best_c:
                best, best_c = [L[:] for L in layers], c
        layers = best

        # 6. horizontal placement (in TB space)
        def gap(a, b):
            ra, rb = a in real or a in lblset, b in real or b in lblset
            if a in real and b in real:
                return self.node_sep
            if ra and rb:
                return self.node_sep * 0.6
            return self.edge_sep

        x = {}
        for L in layers:
            for i, n in enumerate(L):
                w = nsize[n][0]
                x[n] = w / 2 if i == 0 else x[L[i - 1]] + (nsize[L[i - 1]][0] + w) / 2 + gap(L[i - 1], n)

        def place(L, desired, weights):
            offs = [0.0]
            for i in range(1, len(L)):
                offs.append(offs[-1] + (nsize[L[i - 1]][0] + nsize[L[i]][0]) / 2 + gap(L[i - 1], L[i]))
            fit = _pava([d - o for d, o in zip(desired, offs)], weights)
            for n, y, o in zip(L, fit, offs):
                x[n] = y + o

        def center(vals):
            vals = sorted(vals)
            k = len(vals)
            return vals[k // 2] if k % 2 else (vals[k // 2 - 1] + vals[k // 2]) / 2

        for it in range(40):
            downward = it % 2 == 0
            rs = range(1, maxr + 1) if downward else range(maxr - 1, -1, -1)
            for r in rs:
                L = layers[r]
                des, wts = [], []
                for n in L:
                    nb = (up[n] if downward else down[n]) if it < 20 else up[n] + down[n]
                    des.append(center([x[m] for m in nb]) if nb else x[n])
                    wts.append(1.0 if n in real else (2.0 if n in lblset else 6.0))
                place(L, des, wts)
        minx = min((x[n] - nsize[n][0] / 2 for n in nsize), default=0)
        for n in x:
            x[n] += self.margin - minx

        # 7. ports spread along the facing sides
        outs, ins = defaultdict(list), defaultdict(list)
        for eid, a, b, _, _ in oe:
            ch = chains[eid]
            outs[a].append((x[ch[1]], eid))
            ins[b].append((x[ch[-2]], eid))
        port_out, port_in = {}, {}
        for store, groups in ((port_out, outs), (port_in, ins)):
            for n, lst in groups.items():
                lst.sort()
                w, k = nsize[n][0], len(lst)
                if k == 1:
                    store[lst[0][1]] = min(max(lst[0][0], x[n] - w * 0.3), x[n] + w * 0.3)
                else:
                    span = min(w * 0.7, (k - 1) * 26)
                    for i, (_, eid) in enumerate(lst):
                        store[eid] = x[n] - span / 2 + span * i / (k - 1)

        # 8. orthogonal routing: the x of each vertical run, and a track for every horizontal jog
        X, jog, ntr = {}, {}, defaultdict(int)
        if self.ortho:
            runs = defaultdict(list)
            chosen = self._few_bends(oe, chains, rank, x, nsize, real, label_node, port_out, port_in)
            for eid, a, b, _, _ in oe:
                ch = chains[eid]
                xs = chosen[eid]
                for i in range(1, len(xs)):
                    if abs(xs[i] - xs[i - 1]) < 3:
                        xs[i] = xs[i - 1]
                X[eid] = xs
                for i in range(len(xs) - 1):
                    if xs[i] != xs[i + 1]:
                        runs[rank[ch[i]]].append((min(xs[i], xs[i + 1]), max(xs[i], xs[i + 1]), xs[i], xs[i + 1], eid, i))
            for g, items in runs.items():
                items.sort(key=lambda it: (it[0], it[1]))
                placed = []
                for lo, hi, xf, xt, eid, i in items:
                    def ok(t, soft, lo=lo, hi=hi, xf=xf, xt=xt):
                        for lo2, hi2, xf2, xt2, t2 in placed:
                            if t2 == t and lo < hi2 + 8 and lo2 < hi + 8:
                                return False
                            # a leg coming from above must not overlap another's leg going below at the same x
                            if soft and abs(xf - xt2) < 4 and t >= t2:
                                return False
                            if soft and abs(xt - xf2) < 4 and t <= t2:
                                return False
                        return True
                    lim = len(items) + 1
                    t = next((t for t in range(lim) if ok(t, True)), None)
                    if t is None:
                        t = next(t for t in range(lim + 1) if ok(t, False))
                    placed.append((lo, hi, xf, xt, t))
                    jog[(eid, i)] = t
                    ntr[g] = max(ntr[g], t + 1)

        # 9. vertical placement (a gap grows with its tracks)
        real_ranks = {rank[n] for n in real}
        yc, gap_top, gap_m, y = {}, {}, {}, self.margin
        for r, L in enumerate(layers):
            rh = max((nsize[n][1] for n in L), default=0)
            yc[r] = y + rh / 2
            y += rh
            if r < maxr:
                gap_top[r], gap_m[r] = y, 0
                gh = self.rank_sep
                if self.ortho and ntr[r]:
                    mt = self.end_clear if r in real_ranks else 7
                    mb = self.end_clear if r + 1 in real_ranks else 7
                    span = (ntr[r] - 1) * self.track_sep
                    gh = max(self.rank_sep, mt + mb + span)
                    gap_m[r] = mt + (gh - mt - mb - span) / 2
                y += gh

        def T(p):
            return (p[1], p[0]) if H else p

        self.pos = {n: T((x[n], yc[rank[n]])) for n in real}
        self.routes, self.labels, self.reversed = {}, {}, rev
        for eid, a, b, _, _ in oe:
            ch = chains[eid]
            if self.ortho:
                xs = X[eid]
                pts = [(xs[0], yc[rank[a]] + nsize[a][1] / 2)]
                for i in range(len(xs) - 1):
                    if (eid, i) in jog:
                        g = rank[ch[i]]
                        ty = gap_top[g] + gap_m[g] + jog[(eid, i)] * self.track_sep
                        pts += [(xs[i], ty), (xs[i + 1], ty)]
                pts.append((xs[-1], yc[rank[b]] - nsize[b][1] / 2))
            else:
                pts = [(port_out[eid], yc[rank[a]] + nsize[a][1] / 2)]
                pts += [(x[d], yc[rank[d]]) for d in ch[1:-1]]
                pts.append((port_in[eid], yc[rank[b]] - nsize[b][1] / 2))
            if eid in rev:
                pts.reverse()
            self.routes[eid] = [T(p) for p in pts]
            if eid in label_node:
                d = label_node[eid]
                lx = X[eid][ch.index(d)] if self.ortho else x[d]
                self.labels[eid] = T((lx, yc[rank[d]]))
            else:
                p, q = self.routes[eid][len(pts) // 2 - 1], self.routes[eid][len(pts) // 2]
                self.labels[eid] = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        maxx = max([x[n] + nsize[n][0] / 2 for n in nsize] + [0])
        self.width, self.height = (y + self.margin, maxx + self.margin) if H else (maxx + self.margin, y + self.margin)
        self.horizontal = H
        return self


# ----------------------------------------------------------------------------- generic node drawing

def rect(x, y, w, h, cls, rx=6):
    return f'<rect class="{cls}" x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" rx="{rx}"/>'


def box_node(n, cx, cy, w, h):
    """A labelled box: optional kicker (small text above title), title lines, sub lines."""
    x, y = cx - w / 2, cy - h / 2
    out = [f'<g class="dg-node {n.get("cls", "")}" data-node="{esc(n["id"])}" data-id="{esc(n.get("data_id", n["id"]))}">']
    if n.get("href"):
        out.append(f'<a href="{esc(n["href"])}">')
    out.append(tooltip(n.get("tip") or " ".join(n["title"])))
    out.append(rect(x, y, w, h, "dg-box", n.get("rx", 6)))
    if n.get("band"):
        out.append(f'<rect class="dg-band" x="{num(x)}" y="{num(y)}" width="5" height="{num(h)}" rx="2"/>')
    ty = y + 10
    if n.get("kicker"):
        out.append(text([n["kicker"]], cx, ty + 10, 10.5, "dg-kicker"))
        ty += 15
    out.append(text(n["title"], cx, ty + 13, 13.5, "dg-title", lh=18, weight="600"))
    ty += len(n["title"]) * 18
    if n.get("sub"):
        out.append(text(n["sub"], cx, ty + 12, 11, "dg-sub", lh=15))
    if n.get("href"):
        out.append("</a>")
    out.append("</g>")
    return "".join(out)


def measure_box(n, min_w=110, max_w=200):
    tw = max([text_width(t, 13.5) for t in n["title"]] + [text_width(s, 11) for s in n.get("sub", [])]
             + [text_width(n.get("kicker", ""), 10.5)])
    w = max(min_w, min(max_w, tw + 26))
    h = 20 + len(n["title"]) * 18 + (15 if n.get("kicker") else 0) + len(n.get("sub", [])) * 15
    return w, max(h, 44)


def edge_group(e, d, label_svg="", extra=""):
    cls = e.get("cls", "")
    marker = ' marker-end="url(#dg-arrow)"' if e.get("arrow", True) else ""
    start = ' marker-start="url(#dg-arrow-rev)"' if e.get("both") else ""
    tip = tooltip(e["tip"]) if e.get("tip") else ""
    return (f'<g class="dg-edge {cls}" data-from="{esc(e["src"])}" data-to="{esc(e["dst"])}">{tip}'
            f'<path class="dg-hit" d="{d}"/><path class="dg-line" d="{d}"{marker}{start}/>{extra}{label_svg}</g>')


def _fit(lay, box_w=1100, box_h=820):
    """How large the drawing can be shown in a page-sized box (1 = actual size)."""
    return min(1.0, box_w / max(lay.width, 1), box_h / max(lay.height, 1))


class _Packed:
    """Layered layouts of the connected components, packed in rows (shelf packing)."""

    def __init__(self):
        self.pos, self.routes, self.labels = {}, {}, {}
        self.width = self.height = 0
        self.horizontal = False


def _packed_layout(nodes, edges, sizes, labs, direction, node_sep, rank_sep):
    ids = [n["id"] for n in nodes]
    parent = {i: i for i in ids}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for e in edges:
        if e["src"] in parent and e["dst"] in parent:
            parent[find(e["src"])] = find(e["dst"])
    comps = defaultdict(list)
    for i in ids:
        comps[find(i)].append(i)
    lays = []
    for members in comps.values():
        mset = set(members)
        lay = Layered(direction, node_sep=node_sep, rank_sep=rank_sep, edge_sep=18, ortho=True, end_clear=16)
        for i in members:
            lay.add_node(i, *sizes[i])
        for e in edges:
            if e["src"] in mset and e["dst"] in mset:
                lay.add_edge(e["id"], e["src"], e["dst"], labs.get(e["id"]))
        lays.append(lay.run())
    res = _Packed()
    res.horizontal = direction == "LR"
    if len(lays) == 1:
        return lays[0]
    limit = max([lay.width for lay in lays] + [960])
    x = y = row_h = 0
    for lay in lays:
        if x > 0 and x + lay.width > limit:
            x, y, row_h = 0, y + row_h, 0
        sh = lambda p, dx=x, dy=y: (p[0] + dx, p[1] + dy)
        res.pos.update({k: sh(v) for k, v in lay.pos.items()})
        res.routes.update({k: [sh(p) for p in v] for k, v in lay.routes.items()})
        res.labels.update({k: sh(v) for k, v in lay.labels.items()})
        x += lay.width
        row_h = max(row_h, lay.height)
        res.width = max(res.width, x)
    res.height = y + row_h
    return res


def _mid_label(pts, horizontal):
    """Middle of the longest run along the flow direction: where a short inline label sits best."""
    best, at = -1, pts[0]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        ln = abs(x2 - x1) if horizontal else abs(y2 - y1)
        if ln > best:
            best, at = ln, ((x1 + x2) / 2, (y1 + y2) / 2)
    return at


class _Folded:
    """Left-to-right ranks folded into rows, so a long chain reads like lines of text.
    The order inside a rank comes from a layered layout; routes are orthogonal: through the gap
    after the source's column, along the gutter under a row when the target is further on,
    and into the target's left side."""

    def __init__(self, ids, edges, sizes, lab_w=0, box=(1100, 820), margin=24, min_gap=64):
        base = Layered("LR", node_sep=30, rank_sep=60)
        for i in ids:
            base.add_node(i, *sizes[i])
        for e in edges:
            base.add_edge(e["id"], e["src"], e["dst"])
        base.run()
        xs = sorted({round(base.pos[i][0], 1) for i in ids})
        self.rank = {i: xs.index(round(base.pos[i][0], 1)) for i in ids}
        self.cross = {i: base.pos[i][1] for i in ids}
        self.ids, self.edges, self.sizes, self.margin, self.lab_w = ids, edges, sizes, margin, lab_w
        self.gx = max(min_gap, lab_w + 40)
        nr = len(xs)
        best = None
        for k in range(nr, 0, -1):
            self._place(k)
            f = min(1.0, box[0] / self.width, box[1] / self.height)
            if best is None or f > best[0] + 0.02:
                best = (f, k)
        self._place(best[1])
        self.horizontal = True

    def _place(self, k):
        rank, sizes, m = self.rank, self.sizes, self.margin
        nr = max(rank.values()) + 1
        self.k = k
        self.row = {i: rank[i] // k for i in self.ids}
        self.col = {i: rank[i] % k for i in self.ids}
        nrows = (nr - 1) // k + 1
        col_w = [0.0] * k
        for i in self.ids:
            col_w[self.col[i]] = max(col_w[self.col[i]], sizes[i][0])
        # routing demand decides the gutters under the rows
        gut = defaultdict(int)
        for e in self.edges:
            u, v = e["src"], e["dst"]
            if u == v:
                continue
            if self.row[u] == self.row[v] and rank[v] == rank[u] + 1:
                continue
            g = self.row[u] if self.row[v] == self.row[u] else max(self.row[v] - 1, 0) if self.row[v] > self.row[u] else self.row[u]
            gut[g] += 1
        self.gut_n = gut
        row_lo, row_h = [], []
        for R in range(nrows):
            mem = [i for i in self.ids if self.row[i] == R]
            lo = min(self.cross[i] - sizes[i][1] / 2 for i in mem)
            hi = max(self.cross[i] + sizes[i][1] / 2 for i in mem)
            row_lo.append(lo)
            row_h.append(hi - lo)
        # routes into the first column of a later row run down the left margin: give their labels room
        need_left = any(self.col[e["dst"]] == 0 and not (self.row[e["src"]] == self.row[e["dst"]] and rank[e["dst"]] == rank[e["src"]] + 1)
                        for e in self.edges if e["src"] in self.row and e["dst"] in self.row and e["src"] != e["dst"])
        self.lead = self.gx if need_left else 16
        self.col_x, x = [], m + self.lead
        for c in range(k):
            self.col_x.append(x)
            x += col_w[c] + self.gx
        self.col_w = col_w
        self.width = x - self.gx / 2 + max(34, self.lab_w / 2 + 20)
        # edges into the next row leave from below the source, with their label just under it
        down = {self.row[e["src"]] for e in self.edges if e["src"] in self.row and e["dst"] in self.row
                and self.row[e["dst"]] == self.row[e["src"]] + 1}
        self.lz = 34 if self.lab_w else 0
        self.row_top, self.gut_y, self.row_bot, y = [], [], [], m
        for R in range(nrows):
            self.row_top.append(y)
            y += row_h[R]
            self.row_bot.append(y)
            lz = self.lz if R in down else 0
            gh = lz + 26 + 12 * gut[R] if gut[R] else (0 if R == nrows - 1 else 36)
            self.gut_y.append(y + lz + 14)
            y += gh + (18 if R < nrows - 1 else 0)
        self.height = y + m - (0 if gut[nrows - 1] else 0)
        self.pos = {i: (self.col_x[self.col[i]] + col_w[self.col[i]] / 2,
                        self.row_top[self.row[i]] + self.cross[i] - row_lo[self.row[i]]) for i in self.ids}
        self._route()

    def _route(self):
        sizes, pos = self.sizes, self.pos
        chan_n, gut_n = defaultdict(int), defaultdict(int)
        self.routes, self.labels = {}, {}

        def gap_x(c):
            # the gap after column c; -1 is the left margin
            base = self.col_x[c] + self.col_w[c] + self.gx / 2 if c >= 0 else self.col_x[0] - self.lead / 2
            i = chan_n[c]
            chan_n[c] += 1
            return base + [0, 10, -10, 20, -20, 30, -30][i % 7]

        def gutter(R):
            i = gut_n[R]
            gut_n[R] += 1
            return self.gut_y[R] + i * 12

        # ports on the bottom of sources and the top of targets for edges into the next row
        bot, top = defaultdict(list), defaultdict(list)
        for e in self.edges:
            u, v = e["src"], e["dst"]
            if u != v and u in pos and v in pos and self.row[v] == self.row[u] + 1:
                top[v].append((pos[u][0], e["id"]))
                # leave from below only when nothing stands under the source in its column
                if not any(self.row[o] == self.row[u] and self.col[o] == self.col[u] and pos[o][1] > pos[u][1] for o in self.ids if o != u):
                    bot[u].append((pos[v][0], e["id"]))
        port_b, port_t = {}, {}
        for store, groups in ((port_b, bot), (port_t, top)):
            for n, lst in groups.items():
                lst.sort()
                k, w = len(lst), sizes[n][0]
                span = min(w * 0.6, (k - 1) * 30)
                for i, (_, eid) in enumerate(lst):
                    store[eid] = pos[n][0] + (0 if k == 1 else -span / 2 + span * i / (k - 1))
        for e in self.edges:
            u, v = e["src"], e["dst"]
            if u == v or u not in pos or v not in pos:
                continue
            (ux, uy), (vx, vy) = pos[u], pos[v]
            sx, tx = ux + sizes[u][0] / 2, vx - sizes[v][0] / 2
            if e["id"] in port_t:
                ty0, vt = port_t[e["id"]], vy - sizes[v][1] / 2
                yg = gutter(self.row[u])
                if e["id"] in port_b:
                    bx, ub = port_b[e["id"]], uy + sizes[u][1] / 2
                    self.routes[e["id"]] = [(bx, ub), (bx, yg), (ty0, yg), (ty0, vt)]
                else:
                    bx = gap_x(self.col[u])
                    self.routes[e["id"]] = [(sx, uy), (bx, uy), (bx, yg), (ty0, yg), (ty0, vt)]
                self.labels[e["id"]] = (bx, self.row_bot[self.row[u]] + self.lz / 2 + 2)
                continue
            ru, rv = self.rank[u], self.rank[v]
            Ru, Rv = self.row[u], self.row[v]
            pts = [(sx, uy)]
            vert = None
            if Ru == Rv and rv == ru + 1:
                if abs(uy - vy) < 1:
                    pts.append((tx, vy))
                else:
                    xg = gap_x(self.col[u])
                    pts += [(xg, uy), (xg, vy), (tx, vy)]
                    vert = (xg, (uy + vy) / 2)
            else:
                x1 = gap_x(self.col[u])
                g = Ru if Rv == Ru else (max(Rv - 1, 0) if Rv > Ru else Ru)
                yg = gutter(g)
                x2 = gap_x(self.col[v] - 1)
                pts += [(x1, uy), (x1, yg), (x2, yg), (x2, vy), (tx, vy)]
                vert = (x2, (yg + vy) / 2)
            self.routes[e["id"]] = pts
            if vert and abs(pts[-2][1] - pts[-3][1]) >= 34:
                self.labels[e["id"]] = vert
            else:
                # the longest horizontal run
                best = max(zip(pts, pts[1:]), key=lambda pq: abs(pq[1][0] - pq[0][0]) if abs(pq[1][1] - pq[0][1]) < 1 else -1)
                self.labels[e["id"]] = ((best[0][0] + best[1][0]) / 2, best[0][1])


def svg_graph(nodes, edges, title, direction="LR", cls="", node_sep=30, rank_sep=44, inline_labels=False, fold=False):
    """Boxes and labelled arrows with a layered layout.
    nodes: {id, title:[lines], kicker?, sub?:[lines], cls?, href?, band?}
    edges: {id, src, dst, label?, tip?, cls?, arrow?, both?}
    inline_labels: short labels sit on the arrows instead of taking a row of their own
    fold: a long chain may wrap into rows (with inline labels)"""
    sizes = {n["id"]: measure_box(n) for n in nodes}
    lab_lines, labs = {}, {}
    for e in edges:
        if e.get("label"):
            lab_lines[e["id"]] = wrap(e["label"], 120, 11.5, 2)
            labs[e["id"]] = (max(text_width(t, 11.5) for t in lab_lines[e["id"]]) + 12, len(lab_lines[e["id"]]) * 16 + 4)
    if inline_labels:
        lw = max([w for w, _ in labs.values()] + [0])
        lh = max([h for _, h in labs.values()] + [0])
        seps = {"LR": max(rank_sep, lw + 40), "TB": max(rank_sep, lh + 50)}
        layout_labs = {}
    else:
        seps, layout_labs = {"LR": rank_sep, "TB": rank_sep}, labs
    lay = _packed_layout(nodes, edges, sizes, layout_labs, direction, node_sep, seps[direction])
    # a long chain laid out along its rank axis becomes a thin strip: take the direction that fits a page better
    other = "TB" if direction == "LR" else "LR"
    alt = _packed_layout(nodes, edges, sizes, layout_labs, other, node_sep, seps[other])
    if _fit(alt) > _fit(lay) * 1.25:
        lay = alt
    if fold and len(nodes) > 3:
        lw = max([w for w, _ in labs.values()] + [0])
        fl = _Folded([n["id"] for n in nodes], edges, sizes, lw)
        # rows that read left to right beat a tall strip when both fit about as well
        if _fit(fl) > _fit(lay) * 1.1 or (_fit(fl) >= _fit(lay) - 0.06 and fl.width >= fl.height > 0 and lay.height > lay.width):
            lay = fl
    out = [svg_open(lay.width, lay.height, f"dg-graph {cls}", title)]
    ebody = []
    for e in edges:
        if e["id"] not in lay.routes:
            continue
        d = ortho(lay.routes[e["id"]], 8)
        lab = ""
        if e["id"] in lab_lines:
            at = lay.labels[e["id"]] if isinstance(lay, _Folded) else (_mid_label(lay.routes[e["id"]], lay.horizontal) if inline_labels else lay.labels[e["id"]])
            lab = label_box(lab_lines[e["id"]], *at, size=11.5)
        ebody.append(edge_group(e, d, lab))
    out += ebody
    for n in nodes:
        cx, cy = lay.pos[n["id"]]
        out.append(box_node(n, cx, cy, *sizes[n["id"]]))
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- ER diagram

def crow_marks(px, py, dx, dy, many, zero):
    """Crow's-foot notation at an entity border. (dx, dy) points away from the entity."""
    nx, ny = -dy, dx
    d = []
    if many:
        ax, ay = px + dx * 14, py + dy * 14
        for k in (-1, 0, 1):
            d.append(f"M{num(ax)},{num(ay)} L{num(px + nx * 8 * k)},{num(py + ny * 8 * k)}")
    else:
        bx, by = px + dx * 7, py + dy * 7
        d.append(f"M{num(bx - nx * 7)},{num(by - ny * 7)} L{num(bx + nx * 7)},{num(by + ny * 7)}")
    circle = ""
    if zero:
        cx, cy = px + dx * 22, py + dy * 22
        circle = f'<circle class="dg-crow-o" cx="{num(cx)}" cy="{num(cy)}" r="4.5"/>'
    else:
        bx, by = px + dx * 19, py + dy * 19
        d.append(f"M{num(bx - nx * 7)},{num(by - ny * 7)} L{num(bx + nx * 7)},{num(by + ny * 7)}")
    return f'<path class="dg-crow" d="{" ".join(d)}"/>' + circle


def entity_box(e, compact):
    title = wrap(e["name"], 170, 14, 2)
    attrs = [] if (compact or e.get("outside")) else list(e.get("attrs", []))
    shown = attrs[:7]
    more = len(attrs) - len(shown)
    note = [e["note"]] if e.get("outside") and e.get("note") else (wrap(e["xref"], 190, 11, 3) if e.get("xref") else [])
    widths = [text_width(t, 14) for t in title] + [text_width(a[0], 12) + 18 for a in shown] + [text_width(t, 11) for t in note]
    w = max(132 if compact else 150, min(236, max(widths) + 30))
    head = 16 + 13 + len(title) * 19
    body = (len(shown) + (1 if more else 0)) * 18 + 14 if shown else (len(note) * 15 + 12 if note else 0)
    return {"title": title, "shown": shown, "more": more, "note": note, "w": w, "h": head + body, "head": head}


def draw_entity(e, geo, cx, cy):
    w, h, head = geo["w"], geo["h"], geo["head"]
    x, y = cx - w / 2, cy - h / 2
    kind_label = {"resource": "リソース", "event": "イベント"}.get(e.get("kind"), "")
    cls = f'dg-node dg-entity k-{esc(e.get("kind"))}' + (" outside" if e.get("outside") else "")
    out = [f'<g class="{cls}" data-node="{esc(e["id"])}" data-id="{esc(e["id"])}">']
    if e.get("href"):
        out.append(f'<a href="{esc(e["href"])}">')
    out.append(tooltip(f'{e["id"]} {e["name"]}（{kind_label}）', e.get("description")))
    out.append(rect(x, y, w, h, "dg-box", 7))
    r = 7
    out.append(f'<path class="dg-hdr" d="M{num(x)},{num(y + head)} V{num(y + r)} Q{num(x)},{num(y)} {num(x + r)},{num(y)} '
               f'H{num(x + w - r)} Q{num(x + w)},{num(y)} {num(x + w)},{num(y + r)} V{num(y + head)} Z"/>')
    if geo["shown"] or geo["note"]:
        out.append(f'<line class="dg-sep" x1="{num(x)}" y1="{num(y + head)}" x2="{num(x + w)}" y2="{num(y + head)}"/>')
    out.append(text([e["id"] + ("・" + kind_label if kind_label else "")], cx, y + 19, 10.5, "dg-kicker"))
    out.append(text(geo["title"], cx, y + 39, 14, "dg-title", lh=19, weight="700"))
    yy = y + head + 20
    for name, key in geo["shown"]:
        out.append(text([("◆ " if key else "　 ") + name], x + 12, yy, 12, "dg-attr" + (" key" if key else ""), anchor="start"))
        yy += 18
    if geo["more"]:
        out.append(text([f"ほか{geo['more']}項目"], x + 12, yy, 11, "dg-sub", anchor="start"))
    if geo["note"]:
        out.append(text(geo["note"], cx, y + head + 18, 11, "dg-sub", lh=15))
    if e.get("href"):
        out.append("</a>")
    out.append("</g>")
    return "".join(out)


def er_orientation(rel, kinds):
    """Place the 'one' side above the 'many' side; masters (resources) above events."""
    card = rel.get("cardinality", "N:1")
    left, right = card.split(":") if ":" in card else ("N", "1")
    if left == "1" and right in ("N", "M"):
        return rel["from"], rel["to"]
    if left == "N" and right == "1":
        return rel["to"], rel["from"]
    if kinds.get(rel["from"]) == "resource" and kinds.get(rel["to"]) == "event":
        return rel["from"], rel["to"]
    return rel["to"], rel["from"]


def _er_body(entities, rels, compact=False, info=None, node_sep=None):
    """Layout and drawing of entities and relationships; returns (layout, svg body).
    info, when given, receives the geometry: boxes {id: (cx, cy, w, h)}, label boxes and line routes."""
    lay = Layered("TB", node_sep=node_sep or (34 if compact else 44), rank_sep=34, edge_sep=20, ortho=True, end_clear=32)
    geos = {}
    for e in entities:
        geos[e["id"]] = entity_box(e, compact)
        lay.add_node(e["id"], geos[e["id"]]["w"], geos[e["id"]]["h"])
    kinds = {e["id"]: e.get("kind") for e in entities}
    labs = {}
    for r in rels:
        if r["from"] not in geos or r["to"] not in geos:
            continue
        top, bottom = er_orientation(r, kinds)
        labs[r["id"]] = wrap(r.get("verb", ""), 110, 11.5, 2)
        lab = (max(text_width(t, 11.5) for t in labs[r["id"]]) + 14, len(labs[r["id"]]) * 16 + 6)
        lay.add_edge(r["id"], top, bottom, lab)
    lay.run()
    out = []
    for r in rels:
        if r["id"] not in lay.routes:
            continue
        pts = lay.routes[r["id"]]
        top, _ = er_orientation(r, kinds)
        card = r.get("cardinality", "N:1")
        left, right = card.split(":") if ":" in card else ("N", "1")
        opt = r.get("optional") or {}
        # end at `from`: how many `from` per `to`; end at `to`: how many `to` per `from`
        ends = {r["from"]: (left == "N", bool(opt.get("to"))), r["to"]: (right in ("N", "M"), bool(opt.get("from")))}
        first, last = (top, r["from"] if top == r["to"] else r["to"])
        marks = ""
        for node_id, p, q in ((first, pts[0], pts[1]), (last, pts[-1], pts[-2])):
            dy = 1 if q[1] > p[1] else -1
            many, zero = ends[node_id]
            marks += crow_marks(p[0], p[1], 0, dy, many, zero)
        d = ortho(pts, 8)
        lab = label_box(labs[r["id"]], *lay.labels[r["id"]], size=11.5)
        tip = tooltip(f'{r["id"]} {r.get("verb", "")}（{card}）')
        out.append(f'<g class="dg-edge dg-rel" data-from="{esc(r["from"])}" data-to="{esc(r["to"])}">{tip}'
                   f'<path class="dg-hit" d="{d}"/><path class="dg-line" d="{d}"/>{marks}{lab}</g>')
    for e in entities:
        cx, cy = lay.pos[e["id"]]
        out.append(draw_entity(e, geos[e["id"]], cx, cy))
    if info is not None:
        info["boxes"] = {e["id"]: (*lay.pos[e["id"]], geos[e["id"]]["w"], geos[e["id"]]["h"]) for e in entities}
        info["labels"] = [(*lay.labels[rid], max(text_width(t, 11.5) for t in ls) + 10, len(ls) * 16 + 4)
                          for rid, ls in labs.items() if rid in lay.labels]
        info["routes"] = list(lay.routes.values())
    return lay, "".join(out)


def svg_er(entities, rels, title, compact=False):
    """entities: {id, name, kind, attrs:[(name, key)], href, description?, outside?, note?, xref?}
    rels: {id, from, to, verb, cardinality, optional:{from,to}}"""
    lay, body = _er_body(entities, rels, compact)
    return svg_open(lay.width, lay.height, "dg-er", title) + body + "</svg>"


class _GridRouter:
    """Orthogonal routes around rectangular obstacles: A* on a sparse grid made of the obstacles' edges
    and the ends to join. A bend, running along a line already drawn and crossing one all cost extra,
    so routes come out with few bends, apart from each other and with few crossings."""
    BEND, OVER, CROSS = 36.0, 600.0, 22.0

    def __init__(self, obstacles, xs, ys):
        self.xs = sorted({round(v, 1) for v in xs})
        self.ys = sorted({round(v, 1) for v in ys})
        self.ix = {v: i for i, v in enumerate(self.xs)}
        self.iy = {v: i for i, v in enumerate(self.ys)}
        nx, ny = len(self.xs), len(self.ys)
        self.hb, self.vb = set(), set()
        for l, t, r, b in obstacles:
            j0, j1 = bisect.bisect_right(self.ys, t), bisect.bisect_left(self.ys, b)
            i0, i1 = bisect.bisect_right(self.xs, l), bisect.bisect_left(self.xs, r)
            for j in range(j0, j1):
                for i in range(max(i0 - 1, 0), min(i1, nx - 1)):
                    self.hb.add((i, j))
            for i in range(i0, i1):
                for j in range(max(j0 - 1, 0), min(j1, ny - 1)):
                    self.vb.add((i, j))
        self.use_h, self.use_v = defaultdict(int), defaultdict(int)
        self.pt_h, self.pt_v = set(), set()

    def mark(self, pts):
        """Register a drawn line so later routes keep off it and count crossing it."""
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if abs(y1 - y2) < 0.05 and round(y1, 1) in self.iy:
                j = self.iy[round(y1, 1)]
                lo, hi = sorted((x1, x2))
                ia, ib = bisect.bisect_left(self.xs, lo - 0.05), bisect.bisect_right(self.xs, hi + 0.05)
                for i in range(ia, ib - 1):
                    self.use_h[(i, j)] += 1
                for i in range(ia, ib):
                    self.pt_h.add((i, j))
            elif abs(x1 - x2) < 0.05 and round(x1, 1) in self.ix:
                i = self.ix[round(x1, 1)]
                lo, hi = sorted((y1, y2))
                ja, jb = bisect.bisect_left(self.ys, lo - 0.05), bisect.bisect_right(self.ys, hi + 0.05)
                for j in range(ja, jb - 1):
                    self.use_v[(i, j)] += 1
                for j in range(ja, jb):
                    self.pt_v.add((i, j))

    def route(self, s, sd, g, gd):
        """From point s leaving in direction sd to point g arriving in direction gd (0 E, 1 S, 2 W, 3 N)."""
        si, sj = self.ix.get(round(s[0], 1)), self.iy.get(round(s[1], 1))
        gi, gj = self.ix.get(round(g[0], 1)), self.iy.get(round(g[1], 1))
        if None in (si, sj, gi, gj):
            return None
        xs, ys, nx, ny = self.xs, self.ys, len(self.xs), len(self.ys)
        step = ((1, 0), (0, 1), (-1, 0), (0, -1))
        start = (si, sj, sd)
        best, parent = {start: 0.0}, {start: None}
        heap = [(abs(xs[si] - xs[gi]) + abs(ys[sj] - ys[gj]), 0.0, start)]
        goal_cost, goal_state = float("inf"), None
        while heap:
            f, gc, st = heapq.heappop(heap)
            if f >= goal_cost:
                break
            if gc > best.get(st, float("inf")):
                continue
            i, j, d = st
            if i == gi and j == gj:
                tot = gc + (self.BEND if d != gd else 0)
                if tot < goal_cost:
                    goal_cost, goal_state = tot, st
                continue
            for nd in range(4):
                if nd == (d + 2) % 4:
                    continue
                ni, nj = i + step[nd][0], j + step[nd][1]
                if not (0 <= ni < nx and 0 <= nj < ny):
                    continue
                if (nd == 0 and (i, j) in self.hb) or (nd == 2 and (ni, j) in self.hb) \
                        or (nd == 1 and (i, j) in self.vb) or (nd == 3 and (i, nj) in self.vb):
                    continue
                c = gc + abs(xs[ni] - xs[i]) + abs(ys[nj] - ys[j]) + (self.BEND if nd != d else 0)
                if nd in (0, 2):
                    c += self.OVER * self.use_h[(min(i, ni), j)] + (self.CROSS if (ni, nj) in self.pt_v else 0)
                else:
                    c += self.OVER * self.use_v[(i, min(j, nj))] + (self.CROSS if (ni, nj) in self.pt_h else 0)
                ns = (ni, nj, nd)
                if c < best.get(ns, float("inf")):
                    best[ns], parent[ns] = c, st
                    heapq.heappush(heap, (c + abs(xs[ni] - xs[gi]) + abs(ys[nj] - ys[gj]), c, ns))
        if goal_state is None:
            return None
        pts, st = [], goal_state
        while st:
            pts.append((xs[st[0]], ys[st[1]]))
            st = parent[st]
        pts.reverse()
        return _collinear_free(pts)


def _collinear_free(pts):
    out = []
    for p in pts:
        if out and abs(p[0] - out[-1][0]) < 0.01 and abs(p[1] - out[-1][1]) < 0.01:
            continue
        if len(out) >= 2:
            (x0, y0), (x1, y1) = out[-2], out[-1]
            if (abs(x0 - x1) < 0.01 and abs(x1 - p[0]) < 0.01) or (abs(y0 - y1) < 0.01 and abs(y1 - p[1]) < 0.01):
                out[-1] = p
                continue
        out.append(p)
    return out


def svg_er_overview(groups, entities, rels, title, box=(1600, 1150)):
    """All entities in one drawing. Each context is a soft, tinted region (upstream contexts first, regions
    packed in rows) laid out on its own; every relationship is a line between the real boxes. Lines
    across contexts are routed around boxes and labels through the space between the regions.
    groups: [{id, name, kicker, cls, href, members:[entity id]}]"""
    ents = {e["id"]: e for e in entities}
    gof = {m: g["id"] for g in groups for m in g["members"] if m in ents}
    kinds = {e["id"]: e.get("kind") for e in entities}
    inner, cross, order_edges = defaultdict(list), [], []
    for r in rels:
        a, b = r.get("from"), r.get("to")
        if a not in gof or b not in gof:
            continue
        if gof[a] == gof[b]:
            inner[gof[a]].append(r)
        else:
            cross.append(r)
            top, bottom = er_orientation(r, kinds)
            order_edges.append((gof[top], gof[bottom]))
    HEAD, GAP, M = 46, 64, 52
    panels = {}
    for g in groups:
        members = [m for m in g["members"] if m in ents]
        if not members:
            continue
        info = {}
        lay, body = _er_body([{**ents[m], "attrs": [], "outside": False} for m in members], inner[g["id"]], compact=True, info=info, node_sep=76)
        panels[g["id"]] = {"g": g, "lay": lay, "body": body, "info": info,
                           "w": max(lay.width, text_width(g["name"], 15) + 60, 240), "h": lay.height + HEAD - 6}
    # reading order: upstream contexts first
    base = Layered("LR")
    for gid in panels:
        base.add_node(gid, 10, 10)
    for i, (u, v) in enumerate(order_edges):
        if u in panels and v in panels and u != v:
            base.add_edge(f"o{i}", u, v)
    base.run()
    pos_ix = {gid: i for i, gid in enumerate(panels)}
    order = sorted(panels, key=lambda gid: (round(base.pos[gid][0]), pos_ix[gid]))

    def pack(limit):
        rows, cur, cw = [], [], 0.0
        for gid in order:
            w = panels[gid]["w"]
            if cur and cw + GAP + w > limit:
                rows.append(cur)
                cur, cw = [], 0.0
            cw = cw + (GAP if cur else 0) + w
            cur.append(gid)
        if cur:
            rows.append(cur)
        W = max(sum(panels[g]["w"] for g in r) + GAP * (len(r) - 1) for r in rows) + 2 * M
        H = sum(max(panels[g]["h"] for g in r) for r in rows) + GAP * (len(rows) - 1) + 2 * M
        return rows, W, H

    total = sum(pn["w"] for pn in panels.values()) + GAP * (len(panels) - 1)
    widest = max(pn["w"] for pn in panels.values())
    best = None
    for n in range(1, len(panels) + 1):
        rows, W, H = pack(max(widest, total / n + 1))
        f = min(1.0, box[0] / W, box[1] / H)
        if best is None or f > best[0] + 0.01:
            best = (f, rows, W, H)
    _, rows, W, H = best
    # absolute geometry
    boxes, obstacles, xs, ys, inner_routes, own = {}, [], [], [], [], {}
    y = M
    for r in rows:
        x = M
        rh = max(panels[g]["h"] for g in r)
        for gid in r:
            pn = panels[gid]
            pn.update(x=x, y=y, rh=rh, ox=x + (pn["w"] - pn["lay"].width) / 2, oy=y + HEAD - 14)
            ox, oy = pn["ox"], pn["oy"]
            for eid, (cx, cy, w, h) in pn["info"]["boxes"].items():
                boxes[eid] = (cx + ox, cy + oy, w, h, gid)
                own[eid] = (cx + ox - w / 2 - 8, cy + oy - h / 2 - 8, cx + ox + w / 2 + 8, cy + oy + h / 2 + 8)
                obstacles.append(own[eid])
            for lx, ly, lw, lh in pn["info"]["labels"]:
                obstacles.append((lx + ox - lw / 2 - 3, ly + oy - lh / 2 - 3, lx + ox + lw / 2 + 3, ly + oy + lh / 2 + 3))
            for pts in pn["info"]["routes"]:
                inner_routes.append([(px + ox, py + oy) for px, py in pts])
            xs += [x - GAP / 2, x + pn["w"] + GAP / 2]
            # the title bar is no place for a line
            obstacles.append((x, y, x + min(pn["w"], text_width(pn["g"]["name"], 15) + 40), y + HEAD - 18))
            x += pn["w"] + GAP
        ys += [y - GAP / 2, y + rh + GAP / 2]
        y += rh + GAP
    for l, t, r_, b in obstacles:
        xs += [l, r_]
        ys += [t, b]
    for pts in inner_routes:
        xs += [p[0] for p in pts]
        ys += [p[1] for p in pts]
    # ports: lines across contexts leave from the side facing the other end (left or right);
    # an end straight above or below leaves towards the nearer edge of its own region
    STUB = 30
    side_of = {}
    for r in cross:
        for n, o in ((r["from"], r["to"]), (r["to"], r["from"])):
            cx, cy, w, h, gid = boxes[n]
            dx, dy = boxes[o][0] - cx, boxes[o][1] - cy
            if abs(dx) >= 0.6 * abs(dy):
                sd = "R" if dx > 0 else "L"
            else:
                pn = panels[gid]
                sd = "L" if cx - pn["x"] < pn["x"] + pn["w"] - cx else "R"

            def blocked(side, cx=cx, cy=cy, w=w, n=n):
                ex = cx + (w / 2 + STUB if side == "R" else -w / 2 - STUB)
                return any(o is not own[n] and o[0] < ex < o[2] and o[1] < cy < o[3] for o in obstacles)
            if blocked(sd) and not blocked("L" if sd == "R" else "R"):
                sd = "L" if sd == "R" else "R"
            side_of[(r["id"], n)] = sd
    slots = defaultdict(list)
    for (rid, n), sd in side_of.items():
        other = next(r for r in cross if r["id"] == rid)
        o = other["to"] if other["from"] == n else other["from"]
        slots[(n, sd)].append((boxes[o][1], rid))
    port = {}
    for (n, sd), lst in slots.items():
        lst.sort()
        cx, cy, w, h, _ = boxes[n]
        k = len(lst)
        for i, (_, rid) in enumerate(lst):
            py = min(max(cy + (i - (k - 1) / 2) * 14, cy - h / 2 + 8), cy + h / 2 - 8)
            px = cx + (w / 2 if sd == "R" else -w / 2)
            out_x = px + (STUB if sd == "R" else -STUB)
            port[(rid, n)] = ((px, py), (out_x, py), 0 if sd == "R" else 2)
            xs += [px, out_x]
            ys.append(py)
    # extra lanes in wide gaps, so parallel lines can keep apart
    for arr in (xs, ys):
        vals = sorted({round(v, 1) for v in arr})
        for v0, v1 in zip(vals, vals[1:]):
            if v1 - v0 > 36:
                k = int((v1 - v0) // 18)
                arr += [v0 + (v1 - v0) * t / (k + 1) for t in range(1, k + 1)]
    router = _GridRouter(obstacles, xs, ys)
    for pts in inner_routes:
        router.mark(pts)
    routes = {}
    for r in sorted(cross, key=lambda r: abs(boxes[r["from"]][0] - boxes[r["to"]][0]) + abs(boxes[r["from"]][1] - boxes[r["to"]][1])):
        (pa, sa, da), (pb, sb, db) = port[(r["id"], r["from"])], port[(r["id"], r["to"])]
        mid = router.route(sa, da, sb, (db + 2) % 4)
        if not mid:
            mid = [sa, (sa[0], sb[1]), sb]
        pts = _collinear_free([pa] + mid + [pb])
        router.mark(pts)
        routes[r["id"]] = pts
    # drawing: regions, lines across contexts, the contexts' own drawings, then the labels on top
    out = [svg_open(W, H, "dg-er dg-er-ov", title)]
    for gid, pn in panels.items():
        g = pn["g"]
        out.append(f'<g class="dg-region-g {esc(g.get("cls", ""))}" data-node="{esc(gid)}">'
                   + rect(pn["x"], pn["y"], pn["w"], pn["rh"], "dg-region", 18)
                   + f'<rect class="dg-band" x="{num(pn["x"] + 12)}" y="{num(pn["y"] + 12)}" width="4" height="24" rx="2"/>'
                   + (f'<a href="{esc(g["href"])}">' if g.get("href") else "")
                   + text([g.get("kicker", "")], pn["x"] + 24, pn["y"] + 20, 10.5, "dg-kicker", anchor="start")
                   + text([g["name"]], pn["x"] + 24, pn["y"] + 37, 15, "dg-title", anchor="start", weight="700")
                   + ("</a>" if g.get("href") else "") + "</g>")
    labels_svg, placed = [], []
    for r in cross:
        pts = routes[r["id"]]
        card = r.get("cardinality", "N:1")
        left, right = card.split(":") if ":" in card else ("N", "1")
        opt = r.get("optional") or {}
        ends = {r["from"]: (left == "N", bool(opt.get("to"))), r["to"]: (right in ("N", "M"), bool(opt.get("from")))}
        marks = ""
        for n, p, q in ((r["from"], pts[0], pts[1]), (r["to"], pts[-1], pts[-2])):
            dx = 1 if q[0] > p[0] else (-1 if q[0] < p[0] else 0)
            dy = 0 if dx else (1 if q[1] > p[1] else -1)
            marks += crow_marks(p[0], p[1], dx, dy, *ends[n])
        d = ortho(pts, 8)
        tip = tooltip(f'{r["id"]} {ents[r["from"]]["name"]} {r.get("verb", "")} {ents[r["to"]]["name"]}（{card}）')
        out.append(f'<g class="dg-edge dg-rel dg-xrel" data-from="{esc(r["from"])}" data-to="{esc(r["to"])}">{tip}'
                   f'<path class="dg-hit" d="{d}"/><path class="dg-line" d="{d}"/>{marks}</g>')
        # the label sits on the longest run between the two ends, clear of boxes
        lines = wrap(r.get("verb", ""), 110, 11.5, 2)
        lw, lh = max(text_width(t, 11.5) for t in lines) + 10, len(lines) * 16 + 4
        segs = sorted(zip(pts[1:-2], pts[2:-1]), key=lambda pq: -(abs(pq[1][0] - pq[0][0]) + abs(pq[1][1] - pq[0][1]))) or [(pts[0], pts[-1])]
        at = None
        for p, q in segs:
            cx_, cy_ = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
            inside = lw / 2 + 2 < cx_ < W - lw / 2 - 2 and lh / 2 + 2 < cy_ < H - lh / 2 - 2
            if inside and not any(l < cx_ + lw / 2 and cx_ - lw / 2 < r_ and t < cy_ + lh / 2 and cy_ - lh / 2 < b
                                  for l, t, r_, b in obstacles + placed):
                at = (cx_, cy_)
                break
        if not at:
            p, q = segs[0]
            at = (min(max((p[0] + q[0]) / 2, lw / 2 + 2), W - lw / 2 - 2), min(max((p[1] + q[1]) / 2, lh / 2 + 2), H - lh / 2 - 2))
        placed.append((at[0] - lw / 2 - 2, at[1] - lh / 2 - 2, at[0] + lw / 2 + 2, at[1] + lh / 2 + 2))
        labels_svg.append(f'<g class="dg-edge-lab" data-from="{esc(r["from"])}" data-to="{esc(r["to"])}">' + label_box(lines, *at, size=11.5) + "</g>")
    for gid, pn in panels.items():
        out.append(f'<g transform="translate({num(pn["ox"])},{num(pn["oy"])})">{pn["body"]}</g>')
    out += labels_svg
    out.append("</svg>")
    return "".join(out)


def svg_columns(columns, links, title, cls="", col_w=230, gap=120):
    """Items in columns; each link joins neighbouring columns with one S-shaped curve.
    columns: [{title, items:[{id, kicker?, title:[lines], sub?:[lines], cls?, href?, tip?}]}]
    links: [{a, b, cls?}] with b one column to the right of a"""
    col_of = {it["id"]: c for c, col in enumerate(columns) for it in col["items"]}
    items = {it["id"]: it for col in columns for it in col["items"]}
    links = [l for l in links if l["a"] in col_of and l["b"] in col_of and col_of[l["b"]] == col_of[l["a"]] + 1]
    nbr = defaultdict(list)
    for l in links:
        nbr[l["a"]].append(l["b"])
        nbr[l["b"]].append(l["a"])
    order = [[it["id"] for it in col["items"]] for col in columns]
    n = len(columns)
    # barycentre sweeps, alternating direction, keep the given order for items without neighbours
    for sweep in range(8):
        rng = range(1, n) if sweep % 2 == 0 else range(n - 2, -1, -1)
        for c in rng:
            ref = order[c - 1] if sweep % 2 == 0 else order[c + 1]
            at = {i: k for k, i in enumerate(ref)}
            cur = {i: k for k, i in enumerate(order[c])}

            def key(i, at=at, cur=cur):
                ps = [at[j] for j in nbr[i] if j in at]
                return (sum(ps) / len(ps) * (len(order[c]) / max(len(ref), 1)) if ps else cur[i], cur[i])
            order[c] = sorted(order[c], key=key)
    geo = {}
    for i, it in enumerate(items.values()):
        h = 12 + (15 if it.get("kicker") else 0) + len(it["title"]) * 17 + len(it.get("sub", [])) * 15 + 10
        geo[it["id"]] = max(h, 40)
    TOP, NG, M = 46, 10, 20
    heights = [sum(geo[i] for i in col) + NG * max(len(col) - 1, 0) for col in order]
    H = TOP + max(heights + [0]) + M
    W = M * 2 + n * col_w + (n - 1) * gap
    pos = {}
    for c, col in enumerate(order):
        x = M + c * (col_w + gap)
        y = TOP + (H - TOP - M - heights[c]) / 2
        for i in col:
            pos[i] = (x, y)
            y += geo[i] + NG
    # endpoints spread along the facing sides, ordered by where the other end is
    ends = defaultdict(list)
    for k, l in enumerate(links):
        ends[(l["a"], "r")].append((pos[l["b"]][1] + geo[l["b"]] / 2, k))
        ends[(l["b"], "l")].append((pos[l["a"]][1] + geo[l["a"]] / 2, k))
    port = {}
    for (i, side), lst in ends.items():
        lst.sort()
        h = geo[i]
        span = min(h - 16, (len(lst) - 1) * 9)
        for j, (_, k) in enumerate(lst):
            port[(k, side)] = pos[i][1] + h / 2 + (0 if len(lst) == 1 else -span / 2 + span * j / (len(lst) - 1))
    out = [svg_open(W, H, f"dg-cols {cls}", title)]
    for c, col in enumerate(columns):
        x = M + c * (col_w + gap)
        out.append(text([f'{col["title"]}（{len(col["items"])}）'], x + col_w / 2, 24, 13, "dg-coltitle", weight="700"))
    for k, l in enumerate(links):
        xa = pos[l["a"]][0] + col_w
        xb = pos[l["b"]][0]
        d = curve([(xa, port[(k, "r")]), (xb - 2, port[(k, "l")])], True)
        out.append(f'<g class="dg-edge {esc(l.get("cls", ""))}" data-from="{esc(l["a"])}" data-to="{esc(l["b"])}">'
                   f'<path class="dg-hit" d="{d}"/><path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"/></g>')
    for i, it in items.items():
        x, y = pos[i]
        h = geo[i]
        o = [f'<g class="dg-node {esc(it.get("cls", ""))}" data-node="{esc(i)}" data-id="{esc(i)}">']
        if it.get("href"):
            o.append(f'<a href="{esc(it["href"])}">')
        o.append(tooltip(it.get("tip") or " ".join(it["title"])))
        o.append(rect(x, y, col_w, h, "dg-box", 6))
        yy = y + 8
        if it.get("kicker"):
            o.append(text([it["kicker"]], x + 10, yy + 10, 10.5, "dg-kicker", anchor="start"))
            yy += 15
        o.append(text(it["title"], x + 10, yy + 13, 13, "dg-title", anchor="start", lh=17, weight="600"))
        yy += len(it["title"]) * 17
        if it.get("sub"):
            o.append(text(it["sub"], x + 10, yy + 12, 11, "dg-sub", anchor="start", lh=15))
        if it.get("href"):
            o.append("</a>")
        o.append("</g>")
        out.append("".join(o))
    out.append("</svg>")
    return "".join(out)


def svg_line_legend(items, title="線の読み方"):
    """items: [(css class of the edge group, label)]"""
    x, parts = 6, []
    for cls, lab in items:
        parts.append(f'<g class="dg-edge {esc(cls)}"><path class="dg-line" d="M{num(x)},20 L{num(x + 40)},20" marker-end="url(#dg-arrow)"/></g>'
                     + text([lab], x + 48, 24, 12, "dg-sub", anchor="start"))
        x += 48 + text_width(lab, 12) + 24
    return (f'<svg class="dg dg-legend" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(x)} 40" width="{num(x)}" height="40" role="img" aria-label="{esc(title)}">'
            + "".join(parts) + "</svg>")


def svg_er_legend():
    """Small legend explaining crow's-foot ends."""
    items = [("ちょうど1", False, False), ("0または1", False, True), ("1以上", True, False), ("0以上", True, True)]
    w, h = 4 * 150, 40
    out = [svg_open(w, h, "dg-legend", "多重度の記号の読み方")]
    for i, (lab, many, zero) in enumerate(items):
        x0 = i * 150 + 10
        out.append(f'<line class="dg-line" x1="{x0}" y1="20" x2="{x0 + 46}" y2="20"/>')
        out.append(f'<rect class="dg-box" x="{x0 + 46}" y="8" width="10" height="24" rx="2"/>')
        out.append(crow_marks(x0 + 46, 20, -1, 0, many, zero))
        out.append(text([lab], x0 + 64, 24, 12, "dg-sub", anchor="start"))
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- BPMN 2.0 process diagram

def vtext(lines, cx, cy, size, cls="", weight=None, gap=None):
    """Vertical (tategaki) text: columns run right to left, each centred on cy."""
    gap = gap or round(size * 1.4)
    n = len(lines)
    w = f' font-weight="{weight}"' if weight else ""
    out = []
    for i, ln in enumerate(lines):
        x = cx + (n - 1) * gap / 2 - i * gap
        out.append(f'<text class="{cls}" x="{num(x)}" y="{num(cy)}" font-size="{size}" text-anchor="middle"{w} '
                   f'style="writing-mode:vertical-rl;text-orientation:mixed">{esc(ln)}</text>')
    return "".join(out)


def _flow_columns(steps, start):
    """Back edges (DFS from start) and a column per step: longest forward path, no two steps of a lane in one column."""
    S = {s["id"]: s for s in steps}
    back, state = set(), {}

    def dfs(u):
        state[u] = 1
        for v, _ in S[u]["next"]:
            if v not in S:
                continue
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2

    if start in S:
        dfs(start)
    for sid in S:
        if sid not in state:
            dfs(sid)
    fpred, indeg = defaultdict(list), defaultdict(int)
    for s in steps:
        for v, _ in s["next"]:
            if v in S and (s["id"], v) not in back:
                fpred[v].append(s["id"])
                indeg[v] += 1
    order, seen = [], set()
    queue = ([start] if start in S else []) + [s["id"] for s in steps if indeg[s["id"]] == 0 and s["id"] != start]
    while queue:
        u = queue.pop(0)
        if u in seen:
            continue
        seen.add(u)
        order.append(u)
        for v, _ in S[u]["next"]:
            if v in S and (u, v) not in back:
                indeg[v] -= 1
                if indeg[v] == 0:
                    queue.append(v)
    order += [s["id"] for s in steps if s["id"] not in seen]
    col, used = {}, set()
    for u in order:
        c = max((col[p] + 1 for p in fpred[u] if p in col), default=0)
        while (S[u]["lane"], c) in used:
            c += 1
        col[u] = c
        used.add((S[u]["lane"], c))
    return back, col


def svg_swimlane(lanes, steps, start, trigger, title, pool=None):
    """BPMN 2.0 style process: a horizontal pool, one lane per role or system, flow from left to right.
    lanes: [{id, name, kind: person|system|external}]
    steps: [{id, lane, type: task|system|decision|event|wait, action, change, via?, function?,
             next:[(to, when)], end, href, tip}]"""
    TW, D, R = 150, 46, 17          # task width, gateway size, event radius
    GX, LP, TRK = 58, 20, 10        # column gap, lane padding, gutter track spacing
    POOL_W = 36
    S = {s["id"]: s for s in steps}
    lane_ix = {ln["id"]: i for i, ln in enumerate(lanes)}
    back, scol = _flow_columns(steps, start)
    shift = 1 if start in S else 0

    # ---- node footprints (core shape, label above/below, width)
    N = {}
    for s in steps:
        sid, t = s["id"], s.get("type", "task")
        li = lane_ix.get(s["lane"], 0)
        n = {"id": sid, "lane": li, "col": scol[sid] + shift, "s": s}
        if t == "decision":
            lines = wrap(s["action"], 132, 12, 3)
            lw = max(text_width(x, 12) for x in lines + [s["id"]])
            n.update(kind="gateway", w=D, h=D, lines=lines, lw=lw, above=D / 2 + 8 + 14 + len(lines) * 16, below=D / 2)
        elif t in ("event", "wait"):
            lines = wrap(s["action"], 124, 11.5, 3)
            lw = max(text_width(x, 11.5) for x in lines + [s["id"]])
            n.update(kind="event", w=2 * R, h=2 * R, lines=lines, lw=lw, above=R, below=R + 6 + 13 + len(lines) * 15)
        else:
            lines = wrap(s["action"], TW - 30, 13, 4)
            has_tag = bool(s.get("function") or (s.get("via") and s.get("lane_kind") == "person"))
            th = max(70, 26 + len(lines) * 17 + (18 if has_tag else 4) + 6)
            n.update(kind="task", w=TW, h=th, lines=lines, above=th / 2, below=th / 2)
        n["end_ev"] = bool(s.get("end")) and n["kind"] != "event"
        N[sid] = n
    if start in S:
        lines = wrap(trigger or "開始", 128, 11.5, 3)
        st = N[start]
        N["~start"] = {"id": "~start", "lane": st["lane"], "col": 0, "kind": "start", "w": 2 * R, "h": 2 * R,
                       "lines": lines, "lw": max(text_width(x, 11.5) for x in lines), "above": R,
                       "below": R + 6 + len(lines) * 15, "end_ev": False, "s": None}
    occupied = {(n["lane"], n["col"]): k for k, n in N.items()}
    ncols = max([n["col"] for n in N.values()] + [0]) + 1

    def free_h(li, c0, c1):
        return all((li, c) not in occupied for c in range(c0, c1 + 1))

    def free_v(c, l0, l1):
        lo, hi = sorted((l0, l1))
        return all((li, c) not in occupied for li in range(lo + 1, hi))

    # ---- pass 1: exit sides, then a routing plan per edge (gaps and gutters it needs)
    edges = []
    for s in steps:
        u = s["id"]
        outs = [(v, w) for v, w in s["next"] if v in S]
        nu = N[u]
        used = {"right"} if nu["end_ev"] else set()
        fwd = sorted([(v, w) for v, w in outs if not ((u, v) in back or N[v]["col"] <= nu["col"])], key=lambda p: (N[p[0]]["col"], N[p[0]]["lane"]))
        bwd = [(v, w) for v, w in outs if (v, w) not in fwd]
        for v, w in fwd:
            nv = N[v]
            if len(outs) == 1 and "right" not in used:
                side = "right"
            else:
                pref = "right" if nv["lane"] == nu["lane"] else ("bottom" if nv["lane"] > nu["lane"] else "top")
                side = pref if pref not in used else next((x for x in ("right", "bottom", "top") if x not in used), "right")
            used.add(side)
            edges.append({"u": u, "v": v, "when": w, "side": side, "back": False})
        for v, w in bwd:
            pref = ("top", "bottom") if nu["kind"] == "event" else ("bottom", "top")
            side = next((x for x in pref if x not in used), pref[0])
            used.add(side)
            edges.append({"u": u, "v": v, "when": w, "side": side, "back": True})
    exits = defaultdict(set)
    for e in edges:
        exits[e["u"]].add(e["side"])
    chan_n, gut_n = defaultdict(int), defaultdict(int)

    def take_chan(g):
        chan_n[g] += 1
        return (g, chan_n[g] - 1)

    def take_gut(li, where):
        gut_n[(li, where)] += 1
        return (li, where, gut_n[(li, where)] - 1)

    label_need = defaultdict(float)
    for e in edges:
        nu, nv = N[e["u"]], N[e["v"]]
        cu, cv, lu, lv = nu["col"], nv["col"], nu["lane"], nv["lane"]
        if e["back"]:
            e["entry"] = "top" if (e["side"] == "top" or "bottom" in exits[e["v"]] or nv["kind"] == "event") else "bottom"
            wu = "b" if e["side"] == "bottom" else "t"
            wv = "t" if e["entry"] == "top" else "b"
            e["plan"] = "back"
            e["g1"] = take_gut(lu, wu)
            if lv != lu or wu != wv:
                e["c2"] = take_chan(max(cv - 1, 0))
                e["g2"] = take_gut(lv, wv)
        elif e["side"] == "right":
            if lu == lv and free_h(lu, cu + 1, cv - 1):
                e["plan"] = "straight"
            elif lu != lv and free_h(lv, cu + 1, cv - 1):
                e["plan"], e["c1"] = "turn", take_chan(cu)
            elif lu != lv and free_h(lu, cu + 1, cv - 1):
                e["plan"], e["c1"] = "turn", take_chan(cv - 1)
            else:
                e["plan"] = "gutter"
                e["c1"], e["c2"] = take_chan(cu), take_chan(cv - 1)
                e["g1"] = take_gut(lu, "b" if lv >= lu else "t")
        else:
            down = e["side"] == "bottom"
            if lv != lu and (lv > lu) == down and free_v(cu, lu, lv) and (lv, cu) not in occupied and free_h(lv, cu + 1, cv - 1):
                e["plan"] = "ell"
            else:
                e["plan"] = "vgutter"
                e["g1"] = take_gut(lu, "b" if down else "t")
                e["c2"] = take_chan(cv - 1)
        if e["when"] and e["side"] == "right" and e["plan"] in ("straight", "turn", "gutter"):
            lines = wrap(e["when"], 96, 11.5, 2)
            label_need[cu] = max(label_need[cu], max(text_width(x, 11.5) for x in lines) + 26)

    # ---- geometry: columns, then lanes (padding + gutters + tallest footprints)
    def fp_w(n):
        if n["kind"] == "task":
            return TW + (28 + 2 * R if n["end_ev"] else 0)
        if n["kind"] == "gateway":
            return 2 * (n["lw"] + 8) if "top" in exits[n["id"]] else max(D, n["lw"] + 8) + (28 + 2 * R if n["end_ev"] else 0)
        return max(2 * R, n["lw"] + 8) + (28 + 2 * R if n["end_ev"] else 0)

    col_w = [60.0] * ncols
    for n in N.values():
        col_w[n["col"]] = max(col_w[n["col"]], fp_w(n))
    gap_w = [max(GX, 26 + 12 * chan_n[c], label_need[c]) for c in range(ncols)]

    name_cols = {}
    for i, ln in enumerate(lanes):
        name_cols[i] = wrap(ln["name"], 10 ** 6, 14, 1)
    lane_geo = []
    y = 0.0
    for i, ln in enumerate(lanes):
        mine = [n for n in N.values() if n["lane"] == i]
        above = max([n["above"] for n in mine] + [24])
        below = max([n["below"] for n in mine] + [24])
        nt, nb = gut_n[(i, "t")], gut_n[(i, "b")]
        top_pad = LP + (nt * TRK + 4 if nt else 0)
        bot_pad = LP + (nb * TRK + 4 if nb else 0)
        h = top_pad + above + below + bot_pad
        # the lane name runs down the header in up to three columns
        need = text_width(ln["name"], 14)
        ncol = 1 if need + 24 <= max(h, 130) else (2 if need / 2 + 30 <= max(h, 150) else 3)
        h = max(h, 110, need / ncol + 30)
        extra = h - (top_pad + above + below + bot_pad)
        cy = y + top_pad + extra / 2 + above
        name_cols[i] = wrap(ln["name"], h - 20, 14, 3)
        lane_geo.append({"top": y, "h": h, "cy": cy, "above": above, "below": below})
        y += h
    height = y
    LANE_W = 16 + 19 * max([len(c) for c in name_cols.values()] + [1])
    x0 = POOL_W + LANE_W + 22
    col_x, x = [], x0
    for c in range(ncols):
        col_x.append(x)
        x += col_w[c] + gap_w[c]
    width = x - gap_w[-1] + 26 if ncols else x0 + 40

    def core(nid):
        n = N[nid]
        left = col_x[n["col"]] + (col_w[n["col"]] - fp_w(n)) / 2
        if n["kind"] == "task" or (n["end_ev"]):
            cx = left + (n["w"] / 2 if n["kind"] == "task" else (fp_w(n) - 28 - 2 * R) / 2)
        else:
            cx = left + fp_w(n) / 2
        return cx, lane_geo[n["lane"]]["cy"]

    def chan_x(c):
        g, i = c
        k = chan_n[g]
        base = col_x[g] + col_w[g] + gap_w[g] / 2 if g < ncols else x0 - 10
        return base + (i - (k - 1) / 2) * 12

    def gut_y(gk):
        li, where, i = gk
        lg = lane_geo[li]
        if where == "b":
            return lg["cy"] + lg["below"] + 10 + i * TRK
        return lg["cy"] - lg["above"] - 10 - i * TRK

    def side_pt(nid, side):
        cx, cy = core(nid)
        n = N[nid]
        hw, hh = n["w"] / 2, n["h"] / 2
        return {"right": (cx + hw, cy), "left": (cx - hw, cy), "top": (cx, cy - hh), "bottom": (cx, cy + hh)}[side]

    # ---- drawing
    out = [svg_open(width, height, "dg-swim dg-bpmn", title)]
    out.append(f'<rect class="dg-pool" x="0.5" y="0.5" width="{num(width - 1)}" height="{num(height - 1)}"/>')
    out.append(f'<rect class="dg-pool-h" x="0.5" y="0.5" width="{POOL_W}" height="{num(height - 1)}"/>')
    out.append(vtext(wrap(pool or title, height - 24, 13, 2), POOL_W / 2, height / 2, 13, "dg-pool-t", weight="700"))
    for i, ln in enumerate(lanes):
        k = ln.get("kind", "person")
        lg = lane_geo[i]
        out.append(f'<rect class="dg-lane lk-{esc(k)}{" alt" if i % 2 else ""}" x="{POOL_W}" y="{num(lg["top"])}" width="{num(width - POOL_W)}" height="{num(lg["h"])}"/>')
        out.append(f'<rect class="dg-lane-h lk-{esc(k)}" x="{POOL_W}" y="{num(lg["top"])}" width="{num(LANE_W)}" height="{num(lg["h"])}"/>')
        out.append(vtext(name_cols[i], POOL_W + LANE_W / 2, lg["top"] + lg["h"] / 2, 14, "dg-lane-t", weight="700", gap=19))
    edges_svg, nodes_svg, labels_svg = [], [], []
    if "~start" in N:
        ex, ey = side_pt("~start", "right")
        tx, ty = side_pt(start, "left")
        edges_svg.append(f'<g class="dg-edge"><path class="dg-line" d="{ortho([(ex, ey), (tx, ty)])}" marker-end="url(#dg-arrow)"/></g>')
    for e in edges:
        u, v = e["u"], e["v"]
        ex, ey = side_pt(u, e["side"])
        vx, vy = core(v)
        tl = side_pt(v, "left")
        p = e["plan"]
        pts = [(ex, ey)]
        if p == "straight":
            pts.append(tl)
        elif p == "turn":
            xg = chan_x(e["c1"])
            pts += [(xg, ey), (xg, vy), tl]
        elif p == "gutter":
            x1, x2, yg = chan_x(e["c1"]), chan_x(e["c2"]), gut_y(e["g1"])
            pts += [(x1, ey), (x1, yg), (x2, yg), (x2, vy), tl]
        elif p == "ell":
            pts += [(ex, vy), tl]
        elif p == "vgutter":
            yg, x2 = gut_y(e["g1"]), chan_x(e["c2"])
            pts += [(ex, yg), (x2, yg), (x2, vy), tl]
        else:  # back
            entry = e["entry"]
            nv = N[v]
            off = 12 if nv["kind"] == "task" else 0
            tx, ty = side_pt(v, entry)
            tx += off
            yg = gut_y(e["g1"])
            pts.append((ex, yg))
            if "g2" in e:
                xg, yg2 = chan_x(e["c2"]), gut_y(e["g2"])
                pts += [(xg, yg), (xg, yg2), (tx, yg2)]
            else:
                pts.append((tx, yg))
            pts.append((tx, ty))
        cls = "dg-edge" + (" back" if e["back"] else "")
        d = ortho(pts)
        edges_svg.append(f'<g class="{cls}" data-from="{esc(u)}" data-to="{esc(v)}"><path class="dg-hit" d="{d}"/>'
                         f'<path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"/></g>')
        if e["when"]:
            lines = wrap(e["when"], 96, 11.5, 2)
            hw = max(text_width(x, 11.5) for x in lines) / 2 + 5
            hh = len(lines) * 8 + 2
            if e["side"] == "right":
                # on the side away from where the line turns
                above = not (len(pts) > 2 and pts[2][1] < ey)
                lx, ly = ex + 6 + hw, ey - hh - 3 if above else ey + hh + 3
            elif e["side"] == "bottom":
                lx, ly = ex + 7 + hw, ey + hh + 4
            else:
                lx, ly = ex + 7 + hw, ey - hh - 4
            labels_svg.append(f'<g class="dg-edge-lab" data-from="{esc(u)}" data-to="{esc(v)}">'
                              + label_box(lines, lx, ly, 11.5, "dg-elabel dg-when") + "</g>")
    for nid, n in N.items():
        cx, cy = core(nid)
        if n["kind"] == "start":
            nodes_svg.append(f'<g class="dg-node dg-bpmn-ev dg-start-ev"><title>{esc("開始: " + (trigger or ""))}</title>'
                             f'<circle class="dg-ev-c" cx="{num(cx)}" cy="{num(cy)}" r="{R}"/>'
                             + text(n["lines"], cx, cy + R + 16, 11.5, "dg-ev-t", lh=15) + "</g>")
            continue
        nodes_svg.append(draw_step(n, cx, cy, exits[nid]))
        if n["end_ev"]:
            hx = cx + n["w"] / 2
            ecx = hx + 28 + R
            edges_svg.append(f'<g class="dg-edge"><path class="dg-line" d="M{num(hx)},{num(cy)} L{num(ecx - R - 1)},{num(cy)}" marker-end="url(#dg-arrow)"/></g>')
            nodes_svg.append(f'<g class="dg-bpmn-ev dg-end-ev"><title>終了</title><circle class="dg-ev-c" cx="{num(ecx)}" cy="{num(cy)}" r="{R - 1.5}"/></g>')
    out += edges_svg + nodes_svg + labels_svg
    out.append("</svg>")
    return "".join(out)


def _task_icon(kind, x, y):
    """Small BPMN task-type marker at the top-left corner of a task."""
    if kind == "service":
        return (f'<g class="dg-ico"><circle cx="{num(x + 7)}" cy="{num(y + 7)}" r="5.2" class="dg-ico-gear"/>'
                f'<circle cx="{num(x + 7)}" cy="{num(y + 7)}" r="2.2"/></g>')
    if kind == "manual":
        return (f'<g class="dg-ico"><path d="M{num(x + 1)},{num(y + 13)} L{num(x + 1)},{num(y + 7)} Q{num(x + 1)},{num(y + 5)} {num(x + 3)},{num(y + 5)} '
                f'L{num(x + 12)},{num(y + 5)} M{num(x + 5)},{num(y + 8)} L{num(x + 13)},{num(y + 8)} M{num(x + 5)},{num(y + 11)} L{num(x + 12)},{num(y + 11)} '
                f'M{num(x + 1)},{num(y + 13)} L{num(x + 10)},{num(y + 13)}"/></g>')
    return (f'<g class="dg-ico"><circle cx="{num(x + 7)}" cy="{num(y + 4.5)}" r="3"/>'
            f'<path d="M{num(x + 1)},{num(y + 14)} Q{num(x + 1)},{num(y + 8.5)} {num(x + 7)},{num(y + 8.5)} Q{num(x + 13)},{num(y + 8.5)} {num(x + 13)},{num(y + 14)} Z"/></g>')


def _kicker_with_change(s, x, y, anchor="start"):
    chg = {"new": "新規", "changed": "変更"}.get(s.get("change"))
    return (f'<text class="dg-kicker" x="{num(x)}" y="{num(y)}" font-size="10" text-anchor="{anchor}">{esc(s["id"])}'
            + (f'<tspan class="dg-chg-t c-{esc(s.get("change"))}" font-weight="700">・{chg}</tspan>' if chg else "") + "</text>")


def draw_step(n, cx, cy, exits=()):
    s = n["s"]
    t = s.get("type", "task")
    w, h = n["w"], n["h"]
    x, y = cx - w / 2, cy - h / 2
    cls = f'dg-node dg-step t-{esc(t)} c-{esc(s.get("change"))} lk-{esc(s.get("lane_kind", "person"))}' + (" is-end" if s.get("end") else "")
    out = [f'<g class="{cls}" data-node="{esc(s["id"])}" data-id="{esc(s["id"])}">']
    if s.get("href"):
        out.append(f'<a href="{esc(s["href"])}">')
    out.append(tooltip(s.get("tip") or s["action"]))
    if n["kind"] == "gateway":
        out.append(f'<path class="dg-box dg-shape" d="M{num(cx)},{num(y)} L{num(x + w)},{num(cy)} L{num(cx)},{num(y + h)} L{num(x)},{num(cy)} Z"/>')
        k = 8
        out.append(f'<path class="dg-gw-x" d="M{num(cx - k)},{num(cy - k)} L{num(cx + k)},{num(cy + k)} M{num(cx + k)},{num(cy - k)} L{num(cx - k)},{num(cy + k)}"/>')
        lines = n["lines"]
        lb = y - 6 - (len(lines) - 1) * 16          # baseline of the first question line
        if "top" in exits:
            ax, anchor = cx - 8, "end"               # keep clear of the upward exit
        else:
            ax, anchor = cx, "middle"
        out.append(_kicker_with_change(s, ax, lb - 16, anchor))
        out.append(text(lines, ax, lb, 12, "dg-title", anchor=anchor, lh=16, weight="600"))
    elif n["kind"] == "event":
        out.append(f'<circle class="dg-box dg-shape" cx="{num(cx)}" cy="{num(cy)}" r="{num(w / 2)}"/>')
        if not s.get("end"):
            out.append(f'<circle class="dg-box2" cx="{num(cx)}" cy="{num(cy)}" r="{num(w / 2 - 3.5)}"/>')
        if t == "wait":
            out.append(f'<path class="dg-gw-x" d="M{num(cx)},{num(cy - 7)} L{num(cx)},{num(cy)} L{num(cx + 5)},{num(cy + 3)}"/>')
        out.append(_kicker_with_change(s, cx, cy + w / 2 + 15, "middle"))
        out.append(text(n["lines"], cx, cy + w / 2 + 30, 11.5, "dg-title", lh=15, weight="600"))
    else:
        out.append(f'<rect class="dg-box dg-shape" x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" rx="10"/>')
        if s.get("change") in ("new", "changed"):
            out.append(f'<rect class="dg-chgbar" x="{num(x + 1)}" y="{num(y + 10)}" width="3.5" height="{num(h - 20)}" rx="1.5"/>')
        kind = "service" if t == "system" else ("manual" if s.get("via") in ("manual", "paper") else "user")
        out.append(_task_icon(kind, x + 8, y + 6))
        out.append(_kicker_with_change(s, x + 26, y + 17))
        has_tag = bool(s.get("function") or (s.get("via") and s.get("lane_kind") == "person"))
        mid = y + 22 + (h - 22 - (18 if has_tag else 4)) / 2
        out.append(text_centered(n["lines"], cx, mid, 13, "dg-title", lh=17, weight="600"))
        tags = []
        if s.get("via") and s.get("lane_kind") == "person":
            tags.append({"system": "システム", "manual": "手作業", "paper": "紙"}.get(s["via"], s["via"]))
        if s.get("function"):
            tags.append(s["function"])
        if tags:
            out.append(text(["・".join(tags)], cx, y + h - 9, 10.5, "dg-tag"))
    if s.get("href"):
        out.append("</a>")
    out.append("</g>")
    return "".join(out)


def svg_bpmn_legend():
    """Key to the BPMN symbols used in the process diagrams."""
    out_parts = []
    x = 6

    def add(width, svg, label):
        nonlocal x
        out_parts.append(svg(x) + text([label], x + width + 6, 25, 12, "dg-sub", anchor="start"))
        x += width + 12 + text_width(label, 12) + 18

    add(24, lambda x0: f'<circle class="dg-ev-c" cx="{num(x0 + 12)}" cy="21" r="10"/>', "開始")
    add(24, lambda x0: f'<g class="dg-end-ev"><circle class="dg-ev-c" cx="{num(x0 + 12)}" cy="21" r="9.5"/></g>', "終了")
    add(24, lambda x0: f'<g class="dg-step t-event"><circle class="dg-box dg-shape" cx="{num(x0 + 12)}" cy="21" r="10"/><circle class="dg-box2" cx="{num(x0 + 12)}" cy="21" r="7"/></g>', "イベント")
    add(30, lambda x0: f'<g class="dg-step lk-person"><rect class="dg-box dg-shape" x="{num(x0)}" y="9" width="30" height="24" rx="5"/>{_task_icon("user", x0 + 8, 14)}</g>', "人の作業")
    add(30, lambda x0: f'<g class="dg-step lk-person"><rect class="dg-box dg-shape" x="{num(x0)}" y="9" width="30" height="24" rx="5"/>{_task_icon("manual", x0 + 8, 14)}</g>', "手作業")
    add(30, lambda x0: f'<g class="dg-step t-system"><rect class="dg-box dg-shape" x="{num(x0)}" y="9" width="30" height="24" rx="5"/>{_task_icon("service", x0 + 8, 14)}</g>', "システム処理")
    add(26, lambda x0: f'<g class="dg-step t-decision"><path class="dg-box dg-shape" d="M{num(x0 + 13)},8 L{num(x0 + 26)},21 L{num(x0 + 13)},34 L{num(x0)},21 Z"/>'
        f'<path class="dg-gw-x" d="M{num(x0 + 9)},17 L{num(x0 + 17)},25 M{num(x0 + 17)},17 L{num(x0 + 9)},25"/></g>', "分岐（どれか1つへ進む）")
    W = x
    return f'<svg class="dg dg-legend" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(W)} 42" width="{num(W)}" height="42" role="img" aria-label="業務フロー図の記号">' + "".join(out_parts) + "</svg>"


# ----------------------------------------------------------------------------- context diagram

def svg_context(system, actors, externals, title):
    """actors: [{id, name, role, href}]; externals: [{id, name, exchanges, direction, href}]"""
    CW, SW, GAPX, ROWH = 190, 210, 150, 14
    def card(item, sub):
        t = wrap(item["name"], CW - 24, 13.5, 2)
        s = wrap(sub, CW - 24, 11, 2) if sub else []
        return t, s, 18 + len(t) * 18 + len(s) * 15 + 8
    left = [(a, *card(a, a.get("role"))) for a in actors]
    right = [(x, *card(x, None)) for x in externals]
    lh = sum(h for *_, h in left) + ROWH * max(0, len(left) - 1)
    rhh = sum(h for *_, h in right) + ROWH * max(0, len(right) - 1)
    H = max(lh, rhh, 150) + 60
    W = 20 + CW + GAPX + SW + (GAPX + CW if right else 0) + 20
    sx, sy = 20 + CW + GAPX, H / 2
    sys_lines = wrap(system, SW - 30, 16, 2)
    sh = 56 + len(sys_lines) * 22
    out = [svg_open(W, H, "dg-context", title)]
    edges, nodes = [], []

    def column(items, x0, total, kind):
        y = (H - total) / 2
        res = []
        for item, t, s, h in items:
            res.append((item, t, s, x0, y, h))
            y += h + ROWH
        return res

    L = column(left, 20, lh, "actor")
    R = column(right, sx + SW + GAPX, rhh, "xs")
    for i, (item, t, s, x0, y0, h) in enumerate(L):
        py = sy - sh / 2 + 18 + (sh - 36) * ((i + 0.5) / max(1, len(L)))
        d = curve([(x0 + CW, y0 + h / 2), (sx, py)], True)
        edges.append(f'<g class="dg-edge" data-from="{esc(item["id"])}" data-to="SYS"><path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"/></g>')
    for i, (item, t, s, x0, y0, h) in enumerate(R):
        py = sy - sh / 2 + 18 + (sh - 36) * ((i + 0.5) / max(1, len(R)))
        direction = item.get("direction", "both")
        a, b = ((x0, y0 + h / 2), (sx + SW, py)) if direction == "in" else ((sx + SW, py), (x0, y0 + h / 2))
        both = ' marker-start="url(#dg-arrow-rev)"' if direction == "both" else ""
        d = curve([a, b], True)
        lab = ""
        if item.get("exchanges"):
            lines = wrap(item["exchanges"], 130, 11.5, 2)
            lab = label_box(lines, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 11.5)
        edges.append(f'<g class="dg-edge" data-from="{esc(item["id"])}" data-to="SYS"><path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"{both}/>{lab}</g>')
    out += edges
    for (item, t, s, x0, y0, h), kind in [(c, "actor") for c in L] + [(c, "xs") for c in R]:
        n = {"id": item["id"], "title": t, "sub": s, "href": item.get("href"), "cls": f"dg-{kind}",
             "kicker": "人・組織" if kind == "actor" else "外部システム"}
        n["title"] = t
        nodes.append(box_node(n, x0 + CW / 2, y0 + h / 2 + 0, CW, h + 0))
    nodes.append(f'<g class="dg-node dg-system" data-node="SYS"><rect class="dg-box" x="{num(sx)}" y="{num(sy - sh / 2)}" width="{SW}" height="{num(sh)}" rx="14"/>'
                 + text(["対象システム"], sx + SW / 2, sy - sh / 2 + 24, 10.5, "dg-kicker")
                 + text(sys_lines, sx + SW / 2, sy - sh / 2 + 50, 16, "dg-title", lh=22, weight="700") + "</g>")
    out += nodes
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- state diagram

def svg_states(states, transitions, title, terminal=None):
    """states: [str]; transitions: [{from: str|None, to: str, label: str}]; terminal: the states the model declares final.
    Only those are double-framed; a state with no way out that is not declared terminal is dashed (undefined)."""
    if not states:
        return ""
    terminal = set(terminal or [])
    BH, PADX = 40, 34
    widths = [max(84, text_width(s, 13) + 30) for s in states]
    idx = {s: i for i, s in enumerate(states)}
    # gap between neighbours grows with the labels of the arrows between them
    gaps = [60] * max(0, len(states) - 1)
    for t in transitions:
        f, to = t.get("from"), t.get("to")
        if f in idx and to in idx and idx[to] - idx[f] == 1:
            lw = max(text_width(x, 11) for x in wrap(t.get("label", ""), 120, 11, 2)) + 24
            gaps[idx[f]] = max(gaps[idx[f]], lw)
    xs, x = [], PADX + 40
    for i, w in enumerate(widths):
        xs.append(x)
        x += w + (gaps[i] if i < len(gaps) else 0)
    W = x + PADX
    # a single row with arcs only reads well for short lifecycles; branch-heavy ones get a layered layout
    if len(states) > 6 or W > 1000:
        return _svg_states_layered(states, transitions, title, dict(zip(states, widths)), BH, terminal)
    arcs_up = [t for t in transitions if t.get("from") in idx and t.get("to") in idx and idx[t["to"]] - idx[t["from"]] > 1]
    arcs_dn = [t for t in transitions if t.get("from") in idx and t.get("to") in idx and idx[t["to"]] - idx[t["from"]] < 0]
    selfs = [t for t in transitions if t.get("from") in idx and t.get("from") == t.get("to")]
    lvl_up = max([idx[t["to"]] - idx[t["from"]] - 1 for t in arcs_up] + [0])
    lvl_dn = max([idx[t["from"]] - idx[t["to"]] for t in arcs_dn] + [0])
    top = 30 + (lvl_up * 30 + 34 if arcs_up else 0) + (24 if selfs else 0)
    Hh = top + BH + (lvl_dn * 30 + 40 if arcs_dn else 0) + 26
    cy = top + BH / 2
    out = [svg_open(W, Hh, "dg-states", title)]
    outgoing = {t["from"] for t in transitions if t.get("from") in idx and t.get("to") != t.get("from")}

    def cx(s):
        return xs[idx[s]] + widths[idx[s]] / 2

    for t in transitions:
        f, to = t.get("from"), t.get("to")
        if to not in idx:
            continue
        lab_lines = wrap(t.get("label", ""), 120, 11, 2) if t.get("label") else []
        if f is None:
            x0 = xs[idx[to]] - 40
            out.append(f'<circle class="dg-init" cx="{num(x0)}" cy="{num(cy)}" r="7"/>')
            out.append(f'<g class="dg-edge"><path class="dg-line" d="M{num(x0 + 7)},{num(cy)} L{num(xs[idx[to]])},{num(cy)}" marker-end="url(#dg-arrow)"/></g>')
            continue
        if f not in idx:
            continue
        i, j = idx[f], idx[to]
        if j - i == 1:
            x1, x2 = xs[i] + widths[i], xs[j]
            d = f"M{num(x1)},{num(cy)} L{num(x2)},{num(cy)}"
            lab = label_box(lab_lines, (x1 + x2) / 2, cy - 16 - (len(lab_lines) - 1) * 7, 11) if lab_lines else ""
        elif i == j:
            x1 = cx(f)
            y1 = cy - BH / 2
            d = f"M{num(x1 - 14)},{num(y1)} C{num(x1 - 30)},{num(y1 - 34)} {num(x1 + 30)},{num(y1 - 34)} {num(x1 + 14)},{num(y1)}"
            lab = label_box(lab_lines, x1, y1 - 34, 11) if lab_lines else ""
        elif j > i:
            lvl = j - i - 1
            x1, x2 = cx(f) + 10, cx(to) - 10
            y1 = cy - BH / 2
            ay = y1 - 34 - lvl * 30
            d = f"M{num(x1)},{num(y1)} C{num(x1)},{num(ay)} {num(x2)},{num(ay)} {num(x2)},{num(y1)}"
            lab = label_box(lab_lines, (x1 + x2) / 2, y1 - 26 - lvl * 30 - 6, 11) if lab_lines else ""
        else:
            lvl = i - j - 1
            x1, x2 = cx(f) - 10, cx(to) + 10
            y1 = cy + BH / 2
            ay = y1 + 40 + lvl * 30
            d = f"M{num(x1)},{num(y1)} C{num(x1)},{num(ay)} {num(x2)},{num(ay)} {num(x2)},{num(y1)}"
            lab = label_box(lab_lines, (x1 + x2) / 2, y1 + 30 + lvl * 30 + 6, 11) if lab_lines else ""
        out.append(f'<g class="dg-edge" data-from="{esc(f)}" data-to="{esc(to)}"><path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"/>{lab}</g>')
    for s in states:
        i = idx[s]
        out.append(_state_box(s, xs[i] + widths[i] / 2, cy, widths[i], BH, s in terminal, s not in terminal and s not in outgoing))
    out.append("</svg>")
    return "".join(out)


def _state_box(s, cx, cy, w, h, final, undefined=False):
    x = cx - w / 2
    return (f'<g class="dg-node dg-state{" final" if final else ""}{" undefined" if undefined else ""}" data-node="{esc(s)}">'
            + rect(x, cy - h / 2, w, h, "dg-box", 20)
            + (rect(x + 3, cy - h / 2 + 3, w - 6, h - 6, "dg-box2", 17) if final else "")
            + text_centered([s], cx, cy, 13, "dg-title", weight="600") + "</g>")


def _svg_states_layered(states, transitions, title, widths, BH, terminal=frozenset()):
    """Top-down layered state diagram for lifecycles with many states or branches."""
    lay = Layered("TB", node_sep=34, rank_sep=40, edge_sep=18, ortho=True, end_clear=16)
    selfs = defaultdict(list)
    for t in transitions:
        if t.get("from") in widths and t.get("from") == t.get("to"):
            selfs[t["from"]].append(wrap(t.get("label", ""), 120, 11, 2) if t.get("label") else [])
    loop_w = {s: max([max([text_width(x, 11) for x in ls] + [0]) for ls in lst] + [0]) + 40 for s, lst in selfs.items()}
    inits = list(dict.fromkeys(t["to"] for t in transitions if t.get("from") is None and t.get("to") in widths))
    for k, _ in enumerate(inits):
        lay.add_node(f"~init{k}", 14, 14)
    for s in states:
        # room on both sides keeps a self loop and its label clear of the neighbours
        lay.add_node(s, widths[s] + 2 * loop_w.get(s, 0), BH)
    for k, to in enumerate(inits):
        lay.add_edge(f"~ie{k}", f"~init{k}", to)
    labs = {}
    for k, t in enumerate(transitions):
        f, to = t.get("from"), t.get("to")
        if f not in widths or to not in widths or f == to:
            continue
        lines = wrap(t.get("label", ""), 120, 11, 2) if t.get("label") else []
        labs[f"e{k}"] = (f, to, lines)
        lay.add_edge(f"e{k}", f, to, (max(text_width(x, 11) for x in lines) + 12, len(lines) * 15 + 4) if lines else None)
    lay.run()
    out = [svg_open(lay.width, lay.height, "dg-states", title)]
    for k, to in enumerate(inits):
        if f"~ie{k}" in lay.routes:
            ix, iy = lay.pos[f"~init{k}"]
            out.append(f'<circle class="dg-init" cx="{num(ix)}" cy="{num(iy)}" r="7"/>')
            out.append(f'<g class="dg-edge"><path class="dg-line" d="{ortho(lay.routes[f"~ie{k}"], 8)}" marker-end="url(#dg-arrow)"/></g>')
    for eid, (f, to, lines) in labs.items():
        if eid not in lay.routes:
            continue
        lab = label_box(lines, *lay.labels[eid], 11) if lines else ""
        out.append(f'<g class="dg-edge" data-from="{esc(f)}" data-to="{esc(to)}"><path class="dg-line" d="{ortho(lay.routes[eid], 8)}" marker-end="url(#dg-arrow)"/>{lab}</g>')
    outgoing = {t["from"] for t in transitions if t.get("from") in widths and t.get("to") != t.get("from")}
    for s in states:
        cx, cy = lay.pos[s]
        w = widths[s]
        for i, ls in enumerate(selfs.get(s, [])):
            x1, r = cx + w / 2, 22 + i * 10
            d = f"M{num(x1)},{num(cy - 8)} C{num(x1 + r)},{num(cy - 26)} {num(x1 + r)},{num(cy + 26)} {num(x1)},{num(cy + 8)}"
            lab = label_box(ls, x1 + r + 6 + max(text_width(x, 11) for x in ls) / 2, cy, 11) if ls else ""
            out.append(f'<g class="dg-edge" data-from="{esc(s)}" data-to="{esc(s)}"><path class="dg-line" d="{d}" marker-end="url(#dg-arrow)"/>{lab}</g>')
        out.append(_state_box(s, cx, cy, w, BH, s in terminal, s not in terminal and s not in outgoing))
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- trace diagram

def svg_trace(columns, links, title):
    """columns: [{title, items:[{id, label, href}]}]; links: [(id_a, id_b)] between neighbouring columns."""
    CW, CG, NH, NG, TOP = 212, 90, 42, 8, 44
    col_of = {}
    for c, col in enumerate(columns):
        for it in col["items"]:
            col_of[it["id"]] = c
    nb_left = defaultdict(list)
    for a, b in links:
        if a in col_of and b in col_of:
            if col_of[a] + 1 == col_of[b]:
                nb_left[b].append(a)
            elif col_of[b] + 1 == col_of[a]:
                nb_left[a].append(b)
    order = {}
    for c, col in enumerate(columns):
        items = col["items"]
        if c == 0:
            ranked = list(enumerate(items))
        else:
            def key(p, c=c):
                i, it = p
                ps = [order[a] for a in nb_left[it["id"]] if a in order]
                return (sum(ps) / len(ps) if ps else 1e6 + i, i)
            ranked = sorted(enumerate(items), key=key)
        for k, (_, it) in enumerate(ranked):
            order[it["id"]] = k
        col["sorted"] = [it for _, it in ranked]
    hmax = max((len(c["items"]) for c in columns), default=1)
    H = TOP + hmax * (NH + NG) + 20
    W = 20 + len(columns) * CW + (len(columns) - 1) * CG + 20
    pos = {}
    for c, col in enumerate(columns):
        x = 20 + c * (CW + CG)
        h = len(col["items"]) * (NH + NG) - NG
        y0 = TOP + (H - TOP - 20 - h) / 2
        for k, it in enumerate(col["sorted"]):
            pos[it["id"]] = (x, y0 + k * (NH + NG))
    out = [svg_open(W, H, "dg-trace", title)]
    for c, col in enumerate(columns):
        x = 20 + c * (CW + CG)
        out.append(text([f'{col["title"]}（{len(col["items"])}）'], x + CW / 2, 22, 12.5, "dg-coltitle", weight="700"))
    for a, b in links:
        if a not in pos or b not in pos or abs(col_of[a] - col_of[b]) != 1:
            continue
        if col_of[a] > col_of[b]:
            a, b = b, a
        (xa, ya), (xb, yb) = pos[a], pos[b]
        d = curve([(xa + CW, ya + NH / 2), (xb, yb + NH / 2)], True)
        out.append(f'<g class="dg-edge tr-c{col_of[a]}" data-from="{esc(a)}" data-to="{esc(b)}"><path class="dg-line" d="{d}"/></g>')
    for c, col in enumerate(columns):
        for it in col["sorted"]:
            x, y = pos[it["id"]]
            lab = wrap(it["label"], CW - 16, 12, 1)
            out.append(f'<g class="dg-node dg-tnode tr-c{c}" data-node="{esc(it["id"])}" data-id="{esc(it["id"])}" data-col="{c}">'
                       + (f'<a href="{esc(it["href"])}">' if it.get("href") else "")
                       + tooltip(f'{it["id"]} {it["label"]}')
                       + rect(x, y, CW, NH, "dg-box", 5)
                       + text([it["id"]], x + 8, y + 15, 10, "dg-kicker", anchor="start")
                       + text(lab, x + 8, y + 32, 12, "dg-title", anchor="start")
                       + ("</a>" if it.get("href") else "") + "</g>")
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- shared defs and CSS

DEFS = ('<svg class="dg-defs" width="0" height="0" aria-hidden="true" focusable="false" style="position:absolute">'
        '<defs><marker id="dg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
        '<path d="M0,0 L10,5 L0,10 Z" class="dg-arrowhead"/></marker>'
        '<marker id="dg-arrow-rev" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
        '<path d="M10,0 L0,5 L10,10 Z" class="dg-arrowhead"/></marker></defs></svg>')

DIAGRAM_CSS = """
.dg{--dg-fg:#1f2328;--dg-muted:#5b6672;--dg-bg:#ffffff;--dg-soft:#f4f6f8;--dg-line:#8a94a0;--dg-border:#c9d1d9;
--dg-accent:#1d5d9b;--dg-accent-soft:#e7f0f9;--dg-res:#e3f3e8;--dg-res-s:#2f7d4f;--dg-evt:#fde8ec;--dg-evt-s:#b8405a;
--dg-new:#1f6feb;--dg-chg:#b7791f;--dg-cmd:#dbeafe;--dg-cmd-s:#2563eb;--dg-ev:#ffe8cc;--dg-ev-s:#d9640b;--dg-pol:#ede5ff;--dg-pol-s:#7c4ddb;
--dg-agg:#fff4bf;--dg-agg-s:#b08800;--dg-ext:#fde4f1;--dg-ext-s:#c02a7a;--dg-flow:#dcf5e3;--dg-flow-s:#1d8a45;
--dg-core:#1d5d9b;--dg-sup:#0f7a72;--dg-gen:#6b7682;--dg-sup-soft:#e6f4f1;
font-family:"Hiragino Sans","Noto Sans JP","BIZ UDPGothic",Meiryo,sans-serif;color:var(--dg-fg)}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]) .dg{--dg-fg:#e6edf3;--dg-muted:#9aa5b1;--dg-bg:#161b22;--dg-soft:#11161d;--dg-line:#7d8792;--dg-border:#3a434e;
--dg-accent:#6cb6ff;--dg-accent-soft:#16283c;--dg-res:#163323;--dg-res-s:#5cc98a;--dg-evt:#3a1d26;--dg-evt-s:#f08aa0;--dg-new:#58a6ff;--dg-chg:#e3b341;
--dg-cmd:#152a4a;--dg-cmd-s:#6ea8fe;--dg-ev:#3d2610;--dg-ev-s:#f5a35c;--dg-pol:#2a2046;--dg-pol-s:#b69cff;--dg-agg:#3a3210;--dg-agg-s:#e3c34a;
--dg-ext:#3d1a2e;--dg-ext-s:#f07ab8;--dg-flow:#15331f;--dg-flow-s:#5cc98a;--dg-core:#6cb6ff;--dg-sup:#3cc2b6;--dg-gen:#9aa5b1;--dg-sup-soft:#10302b}}
:root[data-theme=dark] .dg{--dg-fg:#e6edf3;--dg-muted:#9aa5b1;--dg-bg:#161b22;--dg-soft:#11161d;--dg-line:#7d8792;--dg-border:#3a434e;
--dg-accent:#6cb6ff;--dg-accent-soft:#16283c;--dg-res:#163323;--dg-res-s:#5cc98a;--dg-evt:#3a1d26;--dg-evt-s:#f08aa0;--dg-new:#58a6ff;--dg-chg:#e3b341;
--dg-cmd:#152a4a;--dg-cmd-s:#6ea8fe;--dg-ev:#3d2610;--dg-ev-s:#f5a35c;--dg-pol:#2a2046;--dg-pol-s:#b69cff;--dg-agg:#3a3210;--dg-agg-s:#e3c34a;
--dg-ext:#3d1a2e;--dg-ext-s:#f07ab8;--dg-flow:#15331f;--dg-flow-s:#5cc98a;--dg-core:#6cb6ff;--dg-sup:#3cc2b6;--dg-gen:#9aa5b1;--dg-sup-soft:#10302b}
.dg text{fill:var(--dg-fg)}
.dg .dg-kicker,.dg .dg-sub,.dg .dg-tag{fill:var(--dg-muted)}
.dg .dg-box{fill:var(--dg-bg);stroke:var(--dg-border);stroke-width:1.2}
.dg .dg-box2{fill:none;stroke:var(--dg-border);stroke-width:1.2}
.dg .dg-band{fill:var(--dg-accent)}
.dg .dg-line{fill:none;stroke:var(--dg-line);stroke-width:1.5}
.dg .dg-hit{fill:none;stroke:transparent;stroke-width:12}
.dg-arrowhead{fill:#8a94a0}
.dg .dg-elabel rect{fill:var(--dg-bg);stroke:var(--dg-border);stroke-width:.8}
.dg .dg-elabel-t{fill:var(--dg-muted)}
.dg .dg-node a{cursor:pointer}
.dg .dg-node a:hover .dg-box,.dg .dg-node a:focus .dg-box{stroke:var(--dg-accent);stroke-width:2}
.dg .dg-crow{fill:none;stroke:var(--dg-line);stroke-width:1.5}
.dg .dg-crow-o{fill:var(--dg-bg);stroke:var(--dg-line);stroke-width:1.5}
.dg .dg-entity.k-resource .dg-hdr{fill:var(--dg-res)}
.dg .dg-entity.k-resource .dg-box{stroke:var(--dg-res-s)}
.dg .dg-entity.k-event .dg-hdr{fill:var(--dg-evt)}
.dg .dg-entity.k-event .dg-box{stroke:var(--dg-evt-s)}
.dg .dg-entity .dg-sep{stroke:var(--dg-border)}
.dg .dg-entity.outside .dg-box{stroke-dasharray:4 3;stroke:var(--dg-border)}
.dg .dg-entity.outside .dg-hdr{fill:var(--dg-soft)}
.dg .dg-attr.key{font-weight:700}
.dg .dg-lane{fill:var(--dg-bg)}
.dg .dg-lane.alt{fill:var(--dg-soft)}
.dg .dg-lane.lk-system{fill:var(--dg-accent-soft)}
.dg .dg-lane-h{fill:var(--dg-soft);stroke:var(--dg-border);stroke-width:1}
.dg .dg-lane-h.lk-system{fill:var(--dg-accent-soft)}
.dg .dg-lane-h.lk-external{fill:var(--dg-ext)}
.dg .dg-step .dg-shape{fill:var(--dg-bg);stroke:var(--dg-border);stroke-width:1.3}
.dg .dg-step.lk-system .dg-shape,.dg .dg-step.t-system .dg-shape{stroke:var(--dg-accent)}
.dg .dg-step.t-decision .dg-shape{fill:var(--dg-agg);stroke:var(--dg-agg-s)}
.dg .dg-step.t-event .dg-shape{fill:var(--dg-ev);stroke:var(--dg-ev-s)}
.dg .dg-step.t-wait .dg-shape{stroke-dasharray:5 3}
.dg .dg-step.c-new .dg-chgbar{fill:var(--dg-new)}
.dg .dg-step.c-changed .dg-chgbar{fill:var(--dg-chg)}
.dg .dg-chg rect{fill:var(--dg-bg);stroke-width:1}
.dg .dg-step.c-new .dg-chg rect{stroke:var(--dg-new)}
.dg .dg-step.c-new .dg-chg-t{fill:var(--dg-new)}
.dg .dg-step.c-changed .dg-chg rect{stroke:var(--dg-chg)}
.dg .dg-step.c-changed .dg-chg-t{fill:var(--dg-chg)}
.dg-bpmn .dg-lane{stroke:var(--dg-border);stroke-width:1}
.dg .dg-pool{fill:none;stroke:var(--dg-border);stroke-width:1.2}
.dg .dg-pool-h{fill:var(--dg-soft);stroke:var(--dg-border);stroke-width:1.2}
.dg .dg-ev-c{fill:var(--dg-bg);stroke:var(--dg-flow-s);stroke-width:1.8}
.dg .dg-end-ev .dg-ev-c{stroke:var(--dg-evt-s);stroke-width:3.6}
.dg .dg-ev-t{fill:var(--dg-muted)}
.dg .dg-gw-x{fill:none;stroke:var(--dg-agg-s);stroke-width:2.6;stroke-linecap:round}
.dg .dg-ico circle,.dg .dg-ico path{fill:none;stroke:var(--dg-muted);stroke-width:1.2}
.dg .dg-ico .dg-ico-gear{stroke-width:2.6;stroke-dasharray:2.1 1.6}
.dg .dg-step.t-event.is-end .dg-shape{stroke-width:3.2}
.dg .dg-panel{fill:var(--dg-soft);stroke:var(--dg-border);stroke-width:1.2}
.dg .dg-xctx .dg-line{stroke-width:2.4;stroke:var(--dg-muted)}
.dg .dg-xlab rect{fill:var(--dg-bg);stroke:var(--dg-muted)}
.dg .dg-xlab .dg-elabel-t{fill:var(--dg-fg);font-weight:600}
.dg .n-ghost .dg-box{fill:var(--dg-soft);stroke:var(--dg-border);stroke-dasharray:4 3}
.dg .n-at .dg-box{fill:var(--dg-cmd);stroke:var(--dg-cmd-s)}
.dg .n-cq .dg-box{fill:var(--dg-bg);stroke:var(--dg-pol-s)}
.dg .n-cq-no .dg-box{fill:var(--dg-evt);stroke:var(--dg-evt-s);stroke-dasharray:5 3}
.dg .dg-edge.lk-create .dg-line{stroke:var(--dg-accent);stroke-width:2.2}
.dg .dg-edge.lk-modify .dg-line{stroke:var(--dg-chg);stroke-width:1.8}
.dg .dg-edge.lk-read .dg-line{stroke:var(--dg-pol-s);stroke-width:1.4;stroke-dasharray:5 3}
.dg .dg-edge.lk-actor .dg-line{stroke:var(--dg-line);stroke-width:1.4}
.dg .dg-region{fill:var(--dg-soft);stroke:none}
.dg .cls-core .dg-region{fill:var(--dg-accent-soft)}
.dg .cls-supporting .dg-region{fill:var(--dg-sup-soft)}
.dg .dg-when rect{fill:var(--dg-agg);stroke:var(--dg-agg-s)}
.dg .dg-when .dg-elabel-t{fill:var(--dg-fg)}
.dg .dg-start-box{fill:var(--dg-flow);stroke:var(--dg-flow-s)}
.dg .dg-end-b{fill:var(--dg-fg)}
.dg .dg-end .dg-end-t{fill:var(--dg-bg)}
.dg .dg-system .dg-box{fill:var(--dg-accent-soft);stroke:var(--dg-accent);stroke-width:2}
.dg .dg-actor .dg-box{stroke:var(--dg-flow-s)}
.dg .dg-xs .dg-box{fill:var(--dg-ext);stroke:var(--dg-ext-s)}
.dg .dg-init{fill:var(--dg-fg)}
.dg .dg-state .dg-box{fill:var(--dg-accent-soft);stroke:var(--dg-accent)}
.dg .dg-state.final .dg-box2{stroke:var(--dg-accent)}
.dg .dg-state.undefined .dg-box{stroke-dasharray:5 4}
.dg .n-cmd .dg-box{fill:var(--dg-cmd);stroke:var(--dg-cmd-s)}
.dg .n-event .dg-box{fill:var(--dg-ev);stroke:var(--dg-ev-s)}
.dg .n-policy .dg-box{fill:var(--dg-pol);stroke:var(--dg-pol-s)}
.dg .n-agg .dg-box{fill:var(--dg-agg);stroke:var(--dg-agg-s)}
.dg .n-ext .dg-box{fill:var(--dg-ext);stroke:var(--dg-ext-s)}
.dg .n-flow .dg-box{fill:var(--dg-flow);stroke:var(--dg-flow-s)}
.dg .n-actor .dg-box{fill:var(--dg-bg);stroke:var(--dg-flow-s)}
.dg .cls-core .dg-band{fill:var(--dg-core)}
.dg .cls-supporting .dg-band{fill:var(--dg-sup)}
.dg .cls-generic .dg-band{fill:var(--dg-gen)}
.dg .n-ot .dg-box{stroke:var(--dg-accent)}
.dg .dg-coltitle{fill:var(--dg-muted)}
.dg .dg-tnode .dg-box{fill:var(--dg-soft)}
.dg .tr-c0 .dg-box{stroke:var(--dg-evt-s)}.dg .tr-c1 .dg-box{stroke:var(--dg-agg-s)}.dg .tr-c2 .dg-box{stroke:var(--dg-flow-s)}
.dg .tr-c3 .dg-box{stroke:var(--dg-cmd-s)}.dg .tr-c4 .dg-box{stroke:var(--dg-res-s)}
.dg .dg-edge.tr-c0 .dg-line{stroke:var(--dg-evt-s);opacity:.55}.dg .dg-edge.tr-c1 .dg-line{stroke:var(--dg-agg-s);opacity:.55}
.dg .dg-edge.tr-c2 .dg-line{stroke:var(--dg-flow-s);opacity:.55}.dg .dg-edge.tr-c3 .dg-line{stroke:var(--dg-cmd-s);opacity:.55}
.dg.dimmed .dg-node:not(.hl),.dg.dimmed .dg-edge:not(.hl){opacity:.18}
.dg .dg-edge.hl .dg-line{stroke:var(--dg-accent);stroke-width:2.4;opacity:1}
.dg .dg-node.hl .dg-box{stroke-width:2.2}
.dg-defs .dg-arrowhead{fill:#8a94a0}
"""
