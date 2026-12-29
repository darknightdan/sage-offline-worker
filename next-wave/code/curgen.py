"""curgen (Grok 2026-11-01, AUDIT 7.17 step 6): hard curriculum v1 generators, ~66 skills. Experiment only.
Tiers: T1 new grid primitives (16: G1 7 + G2 7 + 2 shared), T2 10 matched pairs (A_i = G1 part -> op_i, B_i = G2 part -> op_i, equal depth 2),
T3 10 higher-order/conditional, T4 8 deep chains (4-5 steps of known parts), X 13 cross-domain (list 6, str 3, list ops on grid rows 4).
Every puzzle: 3 train pairs + test; params (colors, k) inferred from train; a puzzle is REJECTED if another param value fits train but
gives a different test answer (well-posed by construction), if any output equals its input, or (composites) if the output equals the
part's own output (the second step must matter). shifted=True: bigger grids (8-12) and the other palette (proof LABEL only).
install(sp1, ml, CUR) wraps gen_node / view / norm / score for these nodes only (in the experiment process; files untouched)."""
import random, json
from collections import Counter
# ---------------- grid basics ----------------
def fh(g): return [r[::-1] for r in g]
def fv(g): return [list(r) for r in g[::-1]]
def T(g): return [list(r) for r in zip(*g)]
def rot(g, k=1):
    for _ in range(k % 4): g = [list(r) for r in zip(*g[::-1])]
    return g
def grav(g, d):
    if d in ("L", "R"): return [([c for c in r if c] + [0] * r.count(0)) if d == "L" else ([0] * r.count(0) + [c for c in r if c]) for r in g]
    return T(grav(T(g), "L" if d == "U" else "R"))
def bord(g, c): h, w = len(g), len(g[0]); return [[c if i in (0, h - 1) or j in (0, w - 1) else g[i][j] for j in range(w)] for i in range(h)]
def comps(g, same=True):
    h, w = len(g), len(g[0]); seen = set(); out = []
    for i in range(h):
        for j in range(w):
            if g[i][j] and (i, j) not in seen:
                st = [(i, j)]; seen.add((i, j)); cc = []
                while st:
                    y, x = st.pop(); cc.append((y, x))
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        a, b = y + dy, x + dx
                        if 0 <= a < h and 0 <= b < w and (a, b) not in seen and g[a][b] and (not same or g[a][b] == g[y][x]): seen.add((a, b)); st.append((a, b))
                out.append(cc)
    return out
def _keep(g, cells): s = set(cells); return [[g[i][j] if (i, j) in s else 0 for j in range(len(g[0]))] for i in range(len(g))]
# ---------------- T1 primitives (g, p) -> grid or None ----------------
def largest(g, p=None):
    cs = comps(g); m = max(map(len, cs)) if cs else 0
    return None if not cs or sum(len(c) == m for c in cs) != 1 else _keep(g, next(c for c in cs if len(c) == m))
def smallest(g, p=None):
    cs = comps(g); m = min(map(len, cs)) if cs else 0
    return None if not cs or sum(len(c) == m for c in cs) != 1 else _keep(g, next(c for c in cs if len(c) == m))
def denoise(g, p=None):
    o = [r[:] for r in g]
    for cc in comps(g):
        if len(cc) == 1: o[cc[0][0]][cc[0][1]] = 0
    return o
def fill_holes(g, c):
    h, w = len(g), len(g[0]); st = [(i, j) for i in range(h) for j in range(w) if (i in (0, h - 1) or j in (0, w - 1)) and g[i][j] == 0]; seen = set(st)
    while st:
        y, x = st.pop()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = y + dy, x + dx
            if 0 <= a < h and 0 <= b < w and (a, b) not in seen and g[a][b] == 0: seen.add((a, b)); st.append((a, b))
    return [[c if g[i][j] == 0 and (i, j) not in seen else g[i][j] for j in range(w)] for i in range(h)]
def crop_bbox(g, p=None):
    cells = [(i, j) for i, r in enumerate(g) for j, x in enumerate(r) if x]
    if not cells: return None
    y0, y1 = min(c[0] for c in cells), max(c[0] for c in cells); x0, x1 = min(c[1] for c in cells), max(c[1] for c in cells)
    return [r[x0:x1 + 1] for r in g[y0:y1 + 1]]
def outline(g, p=None):
    h, w = len(g), len(g[0])
    return [[0 if g[i][j] and 0 < i < h - 1 and 0 < j < w - 1 and all(g[i + a][j + b] == g[i][j] for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))) else g[i][j] for j in range(w)] for i in range(h)]
def upscale2(g, p=None): return [[x for x in r for _ in (0, 1)] for r in g for _ in (0, 1)]
def line_between(g, p=None):
    o = [r[:] for r in g]; pos = {}
    for i, r in enumerate(g):
        for j, x in enumerate(r):
            if x: pos.setdefault(x, []).append((i, j))
    any_ = False
    for c, ps in pos.items():
        if len(ps) == 2:
            (a, b), (y, x) = ps
            if a == y:
                for j in range(min(b, x), max(b, x) + 1):
                    if o[a][j] == 0: o[a][j] = c; any_ = True
            elif b == x:
                for i in range(min(a, y), max(a, y) + 1):
                    if o[i][b] == 0: o[i][b] = c; any_ = True
    return o if any_ else None
def remove_least(g, p=None):
    cnt = Counter(x for r in g for x in r if x).most_common()
    if len(cnt) < 2 or cnt[-1][1] == cnt[-2][1]: return None
    c = cnt[-1][0]; return [[0 if x == c else x for x in r] for r in g]
def size_color(g, p=None):
    o = [[0] * len(g[0]) for _ in g]
    for cc in comps(g, same=False):
        for y, x in cc: o[y][x] = min(9, len(cc))
    return o
def sym_lr(g, p=None):
    w = len(g[0])
    if w % 2: return None
    return [r[:w // 2] + r[:w // 2][::-1] for r in g]
def shift_wrap(g, p=None): return [[r[-1]] + r[:-1] for r in g]
def mirror_cat(g, p=None): return [r + r[::-1] for r in g]
def invert(g, c): return [[0 if x else c for x in r] for r in g]
def majority(g, p=None):
    t = Counter(x for r in g for x in r if x).most_common(2)
    return None if not t or (len(t) > 1 and t[0][1] == t[1][1]) else [[t[0][0]]]
def count_obj(g, p=None): n = len(comps(g)); return [[n]] if 1 <= n <= 9 else None
# ---------------- T3 higher-order / conditional ----------------
def row_sort(g, p=None): return [sorted(r) for r in g]
def col_sort(g, p=None): return T([sorted(r) for r in T(g)])
def row_rev_odd(g, p=None): return [r[::-1] if i % 2 else r[:] for i, r in enumerate(g)]
def row_majority(g, p=None):
    o = []
    for r in g:
        t = Counter(x for x in r if x).most_common(2)
        if not t or (len(t) > 1 and t[0][1] == t[1][1]): return None
        o.append([t[0][0]] * len(r))
    return o
def obj_rank(g, c):   # largest object keeps its color, every other object -> c
    cs = comps(g); m = max(map(len, cs)) if cs else 0
    if len(cs) < 2 or sum(len(x) == m for x in cs) != 1: return None
    o = [r[:] for r in g]
    for x in cs:
        if len(x) != m:
            for y, z in x: o[y][z] = c
    return o
def obj_border_del(g, p=None):
    h, w = len(g), len(g[0]); o = [r[:] for r in g]
    for cc in comps(g, same=False):
        if any(y in (0, h - 1) or x in (0, w - 1) for y, x in cc):
            for y, x in cc: o[y][x] = 0
    return o
def obj_bbox_fill(g, p=None):
    o = [r[:] for r in g]
    for cc in comps(g):
        c = g[cc[0][0]][cc[0][1]]; ys = [a for a, _ in cc]; xs = [b for _, b in cc]
        for i in range(min(ys), max(ys) + 1):
            for j in range(min(xs), max(xs) + 1):
                if o[i][j] == 0: o[i][j] = c
                elif o[i][j] != c: return None
    return o
def if_color_rot(g, c): return rot(g, 1) if any(x == c for r in g for x in r) else T(g)
def cond_flip(g, p=None):
    h = len(g); t = sum(1 for r in g[:h // 2] for x in r if x); b = sum(1 for r in g[h - h // 2:] for x in r if x)
    return None if t == b else (fv(g) if t > b else fh(g))
def if_tall_rot(g, p=None): return rot(g, 1) if len(g) > len(g[0]) else fh(g)
# ---------------- cross-domain ----------------
def l_sort(x, p=None): return sorted(x)
def l_dedupe(x, p=None):
    o = []
    for v in x:
        if v not in o: o.append(v)
    return o
def l_rle(x, p=None):
    o = []
    for v in x:
        if o and o[-2] == v: o[-1] += 1
        else: o += [v, 1]
    return o
def l_cumsum(x, p=None):
    o, s = [], 0
    for v in x: s += v; o.append(s)
    return o
def l_filter(x, p=None): return [v for v in x if v % 2 == 0]
def l_rot(x, k): k %= len(x); return x[k:] + x[:k]
def s_caesar(s, k): return "".join(chr((ord(ch) - 97 + k) % 26 + 97) if ch.isalpha() else ch for ch in s)
def s_revwords(s, p=None): return " ".join(s.split(" ")[::-1])
def s_rle(s, p=None):
    o = ""; i = 0
    while i < len(s):
        j = i
        while j < len(s) and s[j] == s[i]: j += 1
        o += s[i] + str(j - i); i = j
    return o
def g_row_rot(g, k): return [l_rot(r, k) for r in g]
def g_row_sortdesc(g, p=None): return [sorted(r, reverse=True) for r in g]
def g_row_cumsum10(g, p=None): return [[v % 10 for v in l_cumsum(r)] for r in g]
def g_row_dedupe_pad(g, p=None): return [(l_dedupe(r) + [0] * len(r))[:len(r)] for r in g]
# ---------------- samplers ----------------
def _rg(rng, h, w, cols, dens): return [[rng.choice(cols) if rng.random() < dens else 0 for _ in range(w)] for _ in range(h)]
def _blobs(rng, h, w, cols, n):
    g = [[0] * w for _ in range(h)]
    for _ in range(n):
        c = rng.choice(cols); y, x = rng.randrange(h), rng.randrange(w); bh, bw = rng.randint(1, 3), rng.randint(1, 3)
        for i in range(y, min(h, y + bh)):
            for j in range(x, min(w, x + bw)): g[i][j] = c
    return g
def _ring(rng, h, w, cols):
    g = _rg(rng, h, w, cols, 0.12); c = rng.choice(cols); y, x = rng.randint(0, h - 3), rng.randint(0, w - 3); bh, bw = rng.randint(3, h - y), rng.randint(3, w - x)
    for i in range(y, y + bh):
        for j in range(x, x + bw): g[i][j] = c if i in (y, y + bh - 1) or j in (x, x + bw - 1) else 0
    return g
def _pts(rng, h, w, cols):
    g = [[0] * w for _ in range(h)]
    for c in cols[:2]:
        for _ in range(20):
            if rng.random() < 0.5: i = rng.randrange(h); a, b = rng.sample(range(w), 2); ps = [(i, a), (i, b)]
            else: j = rng.randrange(w); a, b = rng.sample(range(h), 2); ps = [(a, j), (b, j)]
            if all(g[y][x] == 0 for y, x in ps): [g[y].__setitem__(x, c) for y, x in ps]; break
    return g
def _solid(rng, h, w, cols):
    g = [[0] * w for _ in range(h)]
    for _ in range(2):
        c = rng.choice(cols); y, x = rng.randrange(h - 2), rng.randrange(w - 2); bh, bw = rng.randint(3, 4), rng.randint(3, 4)
        for i in range(y, min(h, y + bh)):
            for j in range(x, min(w, x + bw)): g[i][j] = c
    return g
def S(kind):
    def f(rng, cols, big):
        lo, hi = (8, 12) if big else (4, 7); h, w = rng.randint(lo, hi), rng.randint(lo, hi)
        if kind == "rand": return _rg(rng, h, w, cols, 0.45)
        if kind == "dense": return _rg(rng, h, w, cols, 0.7)
        if kind == "blobs": return _blobs(rng, h, w, cols, 3 + big * 2)
        if kind == "blobs1": return _blobs(rng, h, w, cols[:1], 3 + big * 2)
        if kind == "noisy": g = _blobs(rng, h, w, cols, 3); [g[rng.randrange(h)].__setitem__(rng.randrange(w), rng.choice(cols)) for _ in range(3)]; return g
        if kind == "ring": return _ring(rng, max(h, 5), max(w, 5), cols)
        if kind == "pts": return _pts(rng, h, w, cols)
        if kind == "solid": return _solid(rng, max(h, 5), max(w, 5), cols)
        if kind == "even": return _rg(rng, h, 2 * rng.randint(2, 3 + big * 2), cols, 0.5)
        if kind == "narrow": return _rg(rng, h, rng.randint(3, 5 + big * 2), cols, 0.5)
        if kind == "small": return _rg(rng, rng.randint(2, 4 + big * 2), rng.randint(2, 4 + big * 2), cols, 0.6)
        if kind == "sparse": return _blobs(rng, h, w, cols, 2) if rng.random() < 0.5 else _rg(rng, h, w, cols, 0.2)
        if kind == "rowmaj": return [[(rc if rng.random() < 0.7 else rng.choice([0] + cols)) for _ in range(w)] for rc in [rng.choice(cols) for _ in range(h)]]
        if kind == "lsh":
            g = [[0] * w for _ in range(h)]
            for c in cols[:rng.randint(1, 3)]:
                y, x = rng.randrange(h - 1), rng.randrange(w - 1); bh, bw = rng.randint(2, min(4, h - y)), rng.randint(2, min(4, w - x))
                for j in range(x, x + bw): g[y][j] = c
                for i in range(y, y + bh): g[i][x] = c
            return g
        if kind == "list": return [rng.randint(0, 9 + big * 20) for _ in range(rng.randint(4, 8 + big * 6))]
        if kind == "listrep": return [v for v in [rng.randint(1, 5 + big * 4) for _ in range(rng.randint(3, 6 + big * 3))] for _ in range(rng.randint(1, 3))]
        if kind == "words": return " ".join("".join(rng.choice("abcdefghij" if not big else "klmnopqrstuvwxyz") for _ in range(rng.randint(2, 5))) for _ in range(rng.randint(2, 4 + big * 2)))
        if kind == "runs": return "".join(rng.choice("abcd" if not big else "wxyz") * rng.randint(1, 4) for _ in range(rng.randint(2, 5 + big * 2)))
        raise KeyError(kind)
    return f
# ---------------- node table: name -> (family, sampler, steps, param kind) ----------------
# steps = list of (fn, uses_param); param kind: None | 'c' (color not in palette) | 'k' (1..3)
B = {"fv": (lambda g, p: fv(g)), "fh": (lambda g, p: fh(g)), "T": (lambda g, p: T(g)), "rot1": (lambda g, p: rot(g, 1)), "rot2": (lambda g, p: rot(g, 2)), "rot3": (lambda g, p: rot(g, 3)),
     "gD": (lambda g, p: grav(g, "D")), "gL": (lambda g, p: grav(g, "L")), "gR": (lambda g, p: grav(g, "R")), "gU": (lambda g, p: grav(g, "U")), "bord": (lambda g, c: bord(g, c))}
T1 = {"largest": (largest, "blobs", None), "smallest": (smallest, "blobs", None), "denoise": (denoise, "noisy", None), "fill_holes": (fill_holes, "ring", "c"),
      "crop_bbox": (crop_bbox, "sparse", None), "outline": (outline, "solid", None), "upscale2": (upscale2, "small", None), "line_between": (line_between, "pts", None),
      "remove_least": (remove_least, "dense", None), "size_color": (size_color, "blobs1", None), "sym_lr": (sym_lr, "even", None), "shift_wrap": (shift_wrap, "rand", None),
      "mirror_cat": (mirror_cat, "narrow", None), "invert": (invert, "rand", "c"), "majority": (majority, "dense", None), "count_obj": (count_obj, "blobs", None)}
G1 = ["largest", "denoise", "fill_holes", "crop_bbox", "outline", "upscale2", "line_between"]
G2 = ["smallest", "remove_least", "size_color", "sym_lr", "shift_wrap", "mirror_cat", "invert"]
SHARED = ["majority", "count_obj"]
OPS2 = ["fv", "rot1", "T", "rot3", "gD", "rot2", "gL", "rot2", "gD", "fh"]
T3 = {"row_sort": (row_sort, "rand", None), "col_sort": (col_sort, "rand", None), "row_rev_odd": (row_rev_odd, "rand", None), "row_majority": (row_majority, "rowmaj", None),
      "obj_rank": (obj_rank, "blobs", "c"), "obj_border_del": (obj_border_del, "sparse", None), "obj_bbox_fill": (obj_bbox_fill, "lsh", None),
      "if_color_rot": (if_color_rot, "rand", "c"), "cond_flip": (cond_flip, "sparse", None), "if_tall_rot": (if_tall_rot, "rand", None)}
T4 = {"d_chain4a": (["gL", "rot1", "gD", "bord"], "rand"), "d_chain5a": (["T", "gR", "bord", "gU", "fh"], "rand"), "d_chain4b": (["fh", "gD", "bord", "rot1"], "rand"),
      "d_chain4c": (["T", "gL", "fv", "bord"], "rand"), "d_chain4d": (["denoise", "gD", "fh", "rot1"], "noisy"), "d_chain5b": (["rot1", "gL", "fv", "gD", "bord"], "rand"),
      "d_chain4e": (["largest", "crop_bbox", "upscale2", "fh"], "blobs"), "d_chain5c": (["fill_holes", "fv", "gL", "T", "rot2"], "ring")}
X = {"l_sort": ("list", l_sort, "list", None), "l_dedupe": ("list", l_dedupe, "listrep", None), "l_rle": ("list", l_rle, "listrep", None), "l_cumsum": ("list", l_cumsum, "list", None),
     "l_filter": ("list", l_filter, "list", None), "l_rot": ("list", l_rot, "list", "k"), "s_caesar": ("str", s_caesar, "words", "k"), "s_revwords": ("str", s_revwords, "words", None),
     "s_rle": ("str", s_rle, "runs", None), "g_row_rot": ("grid", g_row_rot, "rand", "k"), "g_row_sortdesc": ("grid", g_row_sortdesc, "rand", None),
     "g_row_cumsum10": ("grid", g_row_cumsum10, "rand", None), "g_row_dedupe_pad": ("grid", g_row_dedupe_pad, "dense", None)}
def _step(name):
    if name in B: return B[name], name == "bord"
    f, _, pk = T1[name]; return (lambda g, p, f=f: f(g, p)), pk == "c"
SPEC = {}
for n, (f, smp, pk) in T1.items(): SPEC["grid:t1_" + n] = {"fam": "grid", "smp": smp, "steps": [n], "pk": pk, "tier": "T1"}
for i in range(10):
    for side, G in (("a", G1), ("b", G2)):
        part = G[i % 7]; pk = T1[part][2]
        SPEC["grid:t2_p%d%s" % (i, side)] = {"fam": "grid", "smp": T1[part][1], "steps": [part, OPS2[i]], "pk": pk, "tier": "T2", "pair": i, "side": side, "part": part}
for n, (f, smp, pk) in T3.items(): SPEC["grid:t3_" + n] = {"fam": "grid", "smp": smp, "fn": f, "pk": pk, "tier": "T3"}
for n, (st, smp) in T4.items():
    pk = "c" if any(s in ("bord", "fill_holes") for s in st) else None
    SPEC["grid:t4_" + n] = {"fam": "grid", "smp": smp, "steps": st, "pk": pk, "tier": "T4"}
for n, (fam, f, smp, pk) in X.items(): SPEC[fam + ":x_" + n] = {"fam": fam, "smp": smp, "fn": f, "pk": pk, "tier": "X"}
def apply(spec, x, p):
    if "fn" in spec: return spec["fn"](x, p)
    for s in spec["steps"]:
        f, _ = _step(s); x = f(x, p)
        if x is None: return None
    return x
def _params(spec, cols):
    if spec["pk"] == "c": return [c for c in range(1, 10) if c not in cols]
    if spec["pk"] == "k": return [1, 2, 3]
    return [None]
def gen(node, seed, shifted=False):
    sp = SPEC[node]; rng = random.Random(seed)
    pal = list(range(1, 6)) if not shifted else list(range(5, 10))
    for _ in range(300):
        cols = rng.sample(pal, 3); ps = _params(sp, cols); p = rng.choice(ps); smp = S(sp["smp"]); pairs = []
        for _ in range(4):
            x = smp(rng, cols, shifted)
            try: y = apply(sp, x, p)
            except Exception: y = None
            if y is None or y == x or (sp["fam"] == "grid" and (not y or not y[0] or len(y) > 30 or len(y[0]) > 30)): break
            if sp["tier"] == "T2":
                try:
                    if _step(sp["steps"][0])[0](x, p) == y: break
                except Exception: break
            pairs.append((x, y))
        if len(pairs) < 4: continue
        if len({json.dumps(q[1]) for q in pairs}) < (2 if sp["tier"] == "T1" and sp["steps"][0] in ("majority", "count_obj") else 3): continue
        amb = False   # well-posed: every param that fits the 3 train pairs gives the same test answer
        for q in ps:
            if q == p: continue
            try:
                if all(apply(sp, a, q) == b for a, b in pairs[:3]) and apply(sp, pairs[3][0], q) != pairs[3][1]: amb = True; break
            except Exception: pass
        if amb: continue
        return {"family": sp["fam"], "d": 9, "seed": seed, "train": [list(q) for q in pairs[:3]], "test_in": pairs[3][0], "answer": pairs[3][1], "rule": node, "shifted": shifted}
    return None
def ref_solve(node, view):
    """reference solver for acceptance: param search on train using the node's own definition; None if not unique."""
    sp = SPEC[node]; outs = set()
    for q in [None] + list(range(1, 10)) if sp["pk"] else [None]:
        if sp["pk"] == "k" and q not in (1, 2, 3): continue
        if sp["pk"] == "c" and q is None: continue
        try:
            if all(apply(sp, a, q) == b for a, b in view["train"]): outs.add(json.dumps(apply(sp, view["test_in"], q)))
        except Exception: pass
    return json.loads(outs.pop()) if len(outs) == 1 else None
def order(coin):
    """curriculum order for one run. coin 0: G1 parts taught before T2 (A members taught), coin 1: G2 first (B members taught)."""
    first, second = (G1, G2) if coin == 0 else (G2, G1)
    t2 = [n for i in range(10) for n in ("grid:t2_p%da" % i, "grid:t2_p%db" % i)]
    return ["grid:t1_" + n for n in SHARED + first] + t2 + ["grid:t1_" + n for n in second] + sorted(n for n in SPEC if SPEC[n]["tier"] == "T3") \
        + sorted(n for n in SPEC if SPEC[n]["tier"] == "T4") + sorted(n for n in SPEC if SPEC[n]["tier"] == "X")
def coins(nruns=8, seed=20261101):
    """counterbalanced: exactly half the runs per order, permuted in blocks of 4."""
    r = random.Random(seed); out = []
    while len(out) < nruns: b = [0, 0, 1, 1]; r.shuffle(b); out += b
    return out[:nruns]
# ---------------- hooks for the experiment process ----------------
def norm_x(a, fam):
    try:
        if fam == "list": return [int(v) for v in a] if isinstance(a, list) and len(a) <= 60 and all(isinstance(v, int) and abs(v) < 10 ** 9 for v in a) else None
        if fam == "str": return a if isinstance(a, str) and len(a) <= 400 else None
    except Exception: pass
    return None
def install(sp1, ml, CUR, shifted=False):
    og, ov, on, osc = CUR.gen_node, sp1.view, sp1.norm, ml.score
    def gn(mlm, node, seed, d=None):
        if node in SPEC: t = gen(node, seed, shifted); return (t, 9, seed) if t else (None, None, None)
        return og(mlm, node, seed, d)
    def view(t):
        if t.get("family") in ("list", "str"): return {"train": json.loads(json.dumps(t["train"])), "test_in": json.loads(json.dumps(t["test_in"]))}
        return ov(t)
    def norm(a, fam): return norm_x(a, fam) if fam in ("list", "str") else on(a, fam)
    def score(t, ans):
        if t.get("family") in ("list", "str"): return (1, "correct") if ans == t["answer"] else (0, "wrong" if ans is not None else "no parsable answer")
        return osc(t, ans)
    CUR.gen_node, sp1.view, sp1.norm, ml.score = gn, view, norm, score
