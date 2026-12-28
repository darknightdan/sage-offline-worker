"""Read-only offline check of a v5 node (unused nodes are injected into CUR.N in memory only).
Candidates checked with the unchanged 4-gate check (gate, shift, sc1.xcheck, 300 fresh):
  ref    = the node's own generator steps
  prelib = its sc1_prelib chain, if different
  b1     = exp5445 B1 rival-abstain guard, for grids whose ref/prelib hit a cross-type false fit
Never writes live files. Output: one JSON line."""
import sys, os, json, time, random, resource
S = os.environ.get("SAGE_DIR", "/root/.sage")
sys.path.insert(0, S); sys.path.insert(0, S + "/tools"); sys.path.insert(0, S + "/claude/work/exp5445")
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
    if "lc5" in x: d["lc5"] = {k: x["lc5"].get(k) for k in ("ok", "fits", "wrong", "tasks")}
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

def b1(n, ch, r):
    x = r.get("_x")
    if not n.startswith("grid:") or x is None or r.get("res") != "cross-type false fit": return None
    import shadow
    g = shadow.emit(n, list(ch), x)
    if g is None: return {"applied": False}
    b = {"applied": True}
    g_ok, _ = W.gate(n, g); b["gate_ok"] = bool(g_ok)
    s_ok = bool(g_ok and W.shift_check(n, g)[0]); b["shift_ok"] = s_ok
    x2 = SC1.xcheck(W, g, n) if s_ok else {"ok": False}
    strict = all(z.get("ok") is True and z.get("wrong") == 0 and z.get("tasks") == k for z, k in [(x2, 10320), (x2.get("lc5", {}), 9180)])
    b["xcheck"] = xsum(x2); b["xcheck_strict"] = strict
    if strict:
        v, a, w = fresh(n, g); b["fresh"] = [a, w]; b["fresh_valid"] = v
        b["res"] = "PASS" if (w == 0 and v == 300 and a >= 200 and a >= 0.67 * v) else "fresh wrong/refuse"
    else:
        b["res"] = "cross-type false fit"
    return b

def clean(r):
    return {k: v for k, v in r.items() if k != "_x"}

def main():
    n = sys.argv[1]; t0 = time.time()
    out = {"node": n}
    v5 = json.load(open(S + "/cs1/versions/v5/nodes.json"))
    if n not in CUR.N:
        s = v5.get(n)
        if not s: out["res"] = "unknown node"; print(json.dumps(out)); return
        CUR.N[n] = CUR.CS1.cur_node(s); out["injected"] = True
    dom = v5[n]["domain"]; steps = list(v5[n]["steps"])
    out["domain"] = dom; out["steps"] = steps
    try:
        ref = four(n, CE.program_src(dom, steps))
    except Exception as e:
        ref = {"res": "error", "err": repr(e)[:300]}
    b = None
    try: b = b1(n, steps, ref)
    except Exception as e: b = {"res": "error", "err": repr(e)[:300]}
    if b is not None: out["ref_b1"] = b
    out["ref"] = clean(ref)
    try:
        pl = json.load(open(S + "/status/microloop/wq1/sc1_prelib.json"))["nodes"].get(n) or {}
    except Exception:
        pl = {}
    ch = pl.get("chain")
    if ch and list(ch) != steps:
        pdom = pl.get("dom") or dom
        out["prelib_chain"] = ch; out["prelib_dom"] = pdom
        try: pre = four(n, CE.program_src(pdom, list(ch)))
        except Exception as e: pre = {"res": "error", "err": repr(e)[:300]}
        try: pb = b1(n, ch, pre)
        except Exception as e: pb = {"res": "error", "err": repr(e)[:300]}
        if pb is not None: out["prelib_b1"] = pb
        out["prelib"] = clean(pre)
    elif ch:
        out["prelib_chain"] = ch; out["prelib"] = {"res": "same as ref"}
    elif pl:
        out["prelib_skip"] = pl.get("skip")
    passes = []
    for k in ("ref", "ref_b1", "prelib", "prelib_b1"):
        r = out.get(k) or {}
        if r.get("res") == "PASS":
            wrongs = []
            fr = r.get("fresh")
            if isinstance(fr, list) and len(fr) == 2: wrongs.append(fr[1])
            x = r.get("xcheck") or {}
            if isinstance(x.get("wrong"), int): wrongs.append(x["wrong"])
            if isinstance((x.get("lc5") or {}).get("wrong"), int): wrongs.append(x["lc5"]["wrong"])
            if all(w == 0 for w in wrongs): passes.append(k)
    out["passed"] = bool(passes); out["passed_via"] = passes
    out["secs"] = round(time.time() - t0, 1)
    out["maxrss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    print(json.dumps(out), flush=True)
if __name__ == "__main__": main()
