"""Read-only offline B2 (generalized rival-abstain guard) check for any v5/censored node.
Runs unchanged 4 zero-wrong gates (gate, shift_check, sc1.xcheck + lc5_xcheck, 300 fresh 0 wrong >= 200 answered).
1) Tries raw reference v5 steps first.
2) If raw fails ONLY on xcheck (cross-type false fit), parses the conflicting rival node(s) from xcheck/lc5,
   builds a pure-Python rival-abstain guarded solve(task) (B2), and re-runs all 4 unchanged gates (up to 3 rounds
   if >5 rivals existed).
Never writes live files. Outputs one JSON line.
"""
import sys, os, json, re, time, random
S = os.environ.get("SAGE_DIR", "/root/.sage")
sys.path.insert(0, S); sys.path.insert(0, S + "/tools")
import microloop as ML, wq1 as W, sc1 as SC1, cs1enum as CE, curriculum as CUR

def fresh(n, src):
    rr = random.Random(101 + sum(map(ord, n))); v = a = w = 0
    ns = {}; exec(src, ns); fn = ns["solve"]
    for _ in range(1500):
        if v >= 300: break
        try: t, _, _ = CUR.gen_node(ML, n, rr.getrandbits(48), None)
        except Exception: t = None
        if not t: continue
        v += 1
        try: o = fn(t)
        except Exception: o = None
        if o is None: continue
        a += 1; w += json.dumps(o) != json.dumps(t["answer"])
    return v, a, w

def xsum(x):
    d = {k: x.get(k) for k in ("ok", "fits", "wrong", "tasks", "why")}
    if "lc5" in x: d["lc5"] = {k: x["lc5"].get(k) for k in ("ok", "fits", "wrong", "tasks", "why")}
    return d

def four(n, src):
    r = {}
    g_ok, _ = W.gate(n, src); r["gate_ok"] = bool(g_ok)
    if not g_ok: r["res"] = "gate fail"; return r
    s_ok, _ = W.shift_check(n, src); r["shift_ok"] = bool(s_ok)
    if not s_ok: r["res"] = "shift fail"; return r
    x = SC1.xcheck(W, src, n); r["xcheck"] = xsum(x); r["_x"] = x
    if not x.get("ok"): r["res"] = "cross-type false fit"; return r
    v, a, w = fresh(n, src); r["fresh"] = [a, w]; r["fresh_valid"] = v
    r["res"] = "PASS" if (w == 0 and v >= 200 and a >= 200 and a >= 0.67 * v) else "fresh wrong/refuse"
    return r

def parse_rivals(x):
    found = []
    for txt in (str(x.get("why") or ""), str((x.get("lc5") or {}).get("why") or "")):
        for m in re.findall(r"'([a-z]+:[A-Za-z0-9_+]+)'", txt):
            if m not in found:
                found.append(m)
    return found

def pvals_for_chain(dom, ch):
    kinds = {CE.PKIND.get(o) for o in ch} - {None}
    if not kinds:
        return [None]
    return list(CE.pvals(kinds.pop()))

def emit_b2(dom, ch, rival_nodes, v5_nodes):
    base = CE.program_src(dom, ch)
    defined = set(ch)
    rival_chains = []
    extra_ops = []
    # For grid, always include 1-op grid rivals (B1)
    if dom == "grid":
        for o in CE.DOM_OPS["grid"]:
            if o not in defined:
                extra_ops.append(o); defined.add(o)
            ps = list(range(1, 10)) if o in ("g_bord", "g_inv") else [None]
            rival_chains.append(("grid", [o], ps))
    # Add each conflicting sibling node's chain
    seen_rc = set((d, tuple(c)) for d, c, _ in rival_chains)
    for rn in rival_nodes:
        spec = v5_nodes.get(rn)
        if not spec:
            continue
        rdom = spec["domain"]
        rch = list(spec["steps"])
        if any(o not in CE.OPSRC for o in rch):
            continue
        key = (rdom, tuple(rch))
        if key in seen_rc:
            continue
        seen_rc.add(key)
        for o in rch:
            if o not in defined:
                extra_ops.append(o); defined.add(o)
        rival_chains.append((rdom, rch, pvals_for_chain(rdom, rch)))
    if not rival_chains:
        return None
    parts = [base, "\n_candidate = solve\n"]
    for o in extra_ops:
        parts.append(CE.OPSRC[o] + "\n")
    parts.append("_RF = {k: v for k, v in globals().items() if k in %r}\n" % (sorted(defined),))
    parts.append("_RIVALS = %r\n" % (rival_chains,))
    parts.append("""
def _run_rival(rdom, rch, x, p):
    for s in rch:
        try: x = _RF[s](x, p)
        except Exception: return None
        if x is None: return None
        if rdom == "arith" and abs(x) > 10 ** 9: return None
        if rdom in ("list", "nlist") and (len(x) > 60 or any(abs(v) > 10 ** 9 for v in x)): return None
    return x

def solve(task):
    a = _candidate(task)
    if a is None:
        return None
    if "shown" in task:
        s = list(task["shown"])
        for rdom, rch, rps in _RIVALS:
            for p in rps:
                if all(_run_rival(rdom, rch, u, p) == v for u, v in zip(s, s[1:])):
                    out = []; x = s[-1]; ok = True
                    for _ in range(3):
                        x = _run_rival(rdom, rch, x, p)
                        if x is None: ok = False; break
                        out.append(x)
                    if ok and out != a:
                        return None
        return a
    tr = task["train"]
    ti = task["test_in"]
    for rdom, rch, rps in _RIVALS:
        for p in rps:
            if all(_run_rival(rdom, rch, u, p) == v for u, v in tr):
                b = _run_rival(rdom, rch, ti, p)
                if b is not None and b != a:
                    return None
    return a
""")
    return "".join(parts)

def clean(r):
    return {k: v for k, v in r.items() if k != "_x"}

def main():
    n = sys.argv[1]; t0 = time.time()
    out = {"node": n}
    v5 = json.load(open(S + "/cs1/versions/v5/nodes.json"))
    if n not in CUR.N:
        s = v5.get(n)
        if not s:
            out["res"] = "unknown node"; print(json.dumps(out)); return
        CUR.N[n] = CUR.CS1.cur_node(s); out["injected"] = True
    if n not in v5:
        out["res"] = "not in v5"; print(json.dumps(out)); return
    dom = v5[n]["domain"]; steps = list(v5[n]["steps"])
    out["domain"] = dom; out["steps"] = steps
    try:
        ref = four(n, CE.program_src(dom, steps))
    except Exception as e:
        ref = {"res": "error", "err": repr(e)[:300]}
    out["ref"] = clean(ref)
    if ref.get("res") == "PASS":
        out["passed"] = True; out["passed_via"] = "ref"
        out["secs"] = round(time.time() - t0, 1)
        print(json.dumps(out)); return
    # Try B2 rival-abstain guard (up to 3 rounds in case xcheck lists first 5 rivals)
    rivals = []
    cur_r = ref
    b2_res = None
    b2_src = None
    for rnd in range(3):
        if cur_r.get("res") != "cross-type false fit" or not cur_r.get("_x"):
            break
        new_r = parse_rivals(cur_r["_x"])
        added = [r for r in new_r if r not in rivals]
        if not added and rnd > 0:
            break
        rivals.extend(added)
        src = emit_b2(dom, steps, rivals, v5)
        if src is None:
            break
        try:
            cur_r = four(n, src)
        except Exception as e:
            cur_r = {"res": "error", "err": repr(e)[:300]}
        b2_res = clean(cur_r)
        b2_res["rivals"] = list(rivals)
        b2_res["round"] = rnd + 1
        if cur_r.get("res") == "PASS":
            b2_src = src
            break
    if b2_res is not None:
        out["b2"] = b2_res
    if b2_src is not None:
        out["passed"] = True
        out["passed_via"] = "b2"
        out["b2_rivals"] = list(rivals)
        out["b2_src"] = b2_src
    else:
        out["passed"] = False
        out["passed_via"] = None
    out["secs"] = round(time.time() - t0, 1)
    print(json.dumps(out))

if __name__ == "__main__":
    main()
