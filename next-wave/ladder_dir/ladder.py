"""ladder (Grok 2026-11-02, AUDIT 7.22; Dan pt338u "a curriculum that compounds"). Experiment only.
Layered skill ladder over 4 domains (grid, seq = numeric list maps, list, str). Each domain has two matched L0 op pools P and Q (4 ops each).
Coin decides which pool is TAUGHT. Taught pool: its 4 L0 skills are taught; L1 = chain of 2 taught L0; L2 = chain of the two L1 (exactly);
L3 = L2 then L1 (exactly). Untaught pool (control): its L0 are never taught; its L1/L2/L3 members have the SAME depth (2/4/6 ops) but
no contiguous run of ops equals an earlier untaught chain (the library cannot shortcut them). Pair at level n = (taught, untaught).
Higher skills are chains of lower programs by construction. Built on curgen (sampler, param inference, well-posedness, shifted label)."""
import random, sys
sys.path.insert(0, "/root/grok-tmp/llm"); import curgen as CG
def l_rev(x, p=None): return x[::-1]
def l_double(x, p=None): return [2 * v for v in x]
def l_addk(x, k): return [v + k for v in x]
def l_even(x, p=None): r = [v for v in x if v % 2 == 0]; return r or None
def q_diff(x, p=None): return [b - a for a, b in zip(x, x[1:])] if len(x) >= 3 else None
def q_addidx(x, p=None): return [v + i for i, v in enumerate(x)]
def q_mod7(x, p=None): return [v % 7 for v in x]
def q_pmax(x, p=None):
    out, m = [], None
    for v in x: m = v if m is None or v > m else m; out.append(m)
    return out
def q_neg(x, p=None): return [-v for v in x]
def q_odd(x, p=None): r = x[1::2]; return r if len(r) >= 2 else None
def q_mulk(x, k): return [v * (k + 1) for v in x]
def q_sqm(x, p=None): return [(v * v) % 10 for v in x]
def s_rev(s, p=None): return s[::-1]
def s_sortw(s, p=None): return " ".join(sorted(s.split(" ")))
def s_dedup(s, p=None):
    out = []
    for c in s:
        if not out or out[-1] != c: out.append(c)
    return "".join(out)
def s_upper(s, p=None): return s.upper() if s != s.upper() else s.lower()
def s_rotw(s, p=None): w = s.split(" "); return " ".join(w[1:] + w[:1])
def s_vow(s, p=None): return "".join("*" if c in "aeiouAEIOU" else c for c in s)
OPS = {
 "g_fv": (lambda g, p: CG.fv(g), None), "g_rot1": (lambda g, p: CG.rot(g, 1), None), "g_gD": (lambda g, p: CG.grav(g, "D"), None), "g_bord": (CG.bord, "c"),
 "g_fh": (lambda g, p: CG.fh(g), None), "g_T": (lambda g, p: CG.T(g), None), "g_gL": (lambda g, p: CG.grav(g, "L"), None), "g_inv": (CG.invert, "c"),
 "l_sort": (CG.l_sort, None), "l_rev": (l_rev, None), "l_cum": (CG.l_cumsum, None), "l_rotk": (CG.l_rot, "k"),
 "l_dedupe": (CG.l_dedupe, None), "l_even": (l_even, None), "l_double": (l_double, None), "l_addk": (l_addk, "k"),
 "q_diff": (q_diff, None), "q_addidx": (q_addidx, None), "q_mod7": (q_mod7, None), "q_mulk": (q_mulk, "k"),
 "q_pmax": (q_pmax, None), "q_neg": (q_neg, None), "q_odd": (q_odd, None), "q_sqm": (q_sqm, None),
 "s_rev": (s_rev, None), "s_sortw": (s_sortw, None), "s_caesar": (CG.s_caesar, "k"), "s_revw": (CG.s_revwords, None),
 "s_dedup": (s_dedup, None), "s_upper": (s_upper, None), "s_rotw": (s_rotw, None), "s_vow": (s_vow, None)}
DOM = {"grid": ("grid", "rand", ["g_fv", "g_rot1", "g_gD", "g_bord"], ["g_fh", "g_T", "g_gL", "g_inv"]),
       "seq": ("list", "list", ["q_diff", "q_addidx", "q_mod7", "q_mulk"], ["q_pmax", "q_neg", "q_odd", "q_sqm"]),
       "list": ("list", "list", ["l_sort", "l_rev", "l_cum", "l_rotk"], ["l_dedupe", "l_even", "l_double", "l_addk"]),
       "str": ("str", "words", ["s_rev", "s_sortw", "s_caesar", "s_revw"], ["s_dedup", "s_upper", "s_rotw", "s_vow"])}
_orig_step = CG._step
def _step(name):
    if name in OPS: return OPS[name][0], OPS[name][1] == "c"
    return _orig_step(name)
CG._step = _step
def _pk(steps):
    ks = {OPS[s][1] for s in steps} - {None}
    return None if not ks else (ks.pop() if len(ks) == 1 else "BAD")
def _subs(ch): return {tuple(ch[i:i + 2]) for i in range(len(ch) - 1)}
def build(coin):
    spec, per = {}, []
    for dom, (fam, smp, P, Q) in DOM.items():
        T_, U_ = (P, Q) if coin == 0 else (Q, P)
        t1a, t1b = [T_[0], T_[1]], [T_[2], T_[3]]; t2a, t2b = t1a + t1b, t1b + t1a; t3 = t2a + t1a
        u1a, u1b = [U_[0], U_[1]], [U_[2], U_[3]]; seen = [u1a, u1b]
        def fresh(depth, seed):
            rr = random.Random(seed)
            for _ in range(20000):
                ch = [rr.choice(U_) for _ in range(depth)]
                if any(ch[i] == ch[i + 1] for i in range(depth - 1)) or _pk(ch) == "BAD": continue
                if any(ch[i:i + len(e)] == e for e in seen for i in range(len(ch) - len(e) + 1)): continue
                return ch
            raise RuntimeError("no fresh chain " + dom)
        u2a = fresh(4, dom + "u2a"); seen.append(u2a); u2b = fresh(4, dom + "u2b"); seen.append(u2b); u3 = fresh(6, dom + "u3")
        def add(name, steps, lvl, pair=None, side=None):
            n = "%s:lad_%s_%s" % (fam, dom, name)
            spec[n] = {"fam": fam, "smp": smp, "steps": steps, "pk": _pk(steps), "tier": "LAD", "level": lvl, "dom": dom, "pair": pair, "side": side}; return n
        L0 = [add("L0_" + op, [op], 0) for op in T_]
        mk = lambda lvl, items: [(add("L%d_%d_t" % (lvl, i), t, lvl, "%s%d_%d" % (dom, lvl, i), "taught"), add("L%d_%d_u" % (lvl, i), u, lvl, "%s%d_%d" % (dom, lvl, i), "untaught")) for i, (t, u) in enumerate(items)]
        per.append((L0, mk(1, [(t1a, u1a), (t1b, u1b)]), mk(2, [(t2a, u2a), (t2b, u2b)]), mk(3, [(t3, u3)])))
    seq = []
    for lvl in range(4):
        for di, d in enumerate(per):
            if lvl == 0: seq += d[0]; continue
            for j, (t, u) in enumerate(d[lvl]): seq += [t, u] if (di + j + coin) % 2 == 0 else [u, t]
    return spec, seq
def install(sp1, ml, CUR, coin, shifted=False):
    spec, seq = build(coin); CG.SPEC.update(spec); CG.install(sp1, ml, CUR, shifted)
    import json as _j, re as _re
    _ol = ml.leaks
    def leaks(t, txt):   # process-local: microloop.leaks assumes grid/seq answers; list/str get the same literal-answer check
        if t.get("family") == "list":
            if ml.leaks_rule(t, txt): return True
            s = _re.sub(r"\s+", "", txt or ""); return _j.dumps(t["answer"]).replace(" ", "") in s
        if t.get("family") == "str":
            if ml.leaks_rule(t, txt): return True
            return len(t["answer"]) >= 6 and t["answer"] in (txt or "")
        return _ol(t, txt)
    ml.leaks = leaks
    return seq
def coins(): return [0, 1, 1, 0]
