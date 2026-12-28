"""Read-only offline replay of the ladder_live 4-gate check for one node, plus exp5445 B1 guard for grids.
Never writes prelib/queue/state. Output: one JSON line."""
import sys, os, json, time, random, resource
sys.path.insert(0, "/root/.sage"); sys.path.insert(0, "/root/.sage/tools")
sys.path.insert(0, "/root/.sage/claude/work/exp5445")
import microloop as ML, wq1 as W, sc1 as SC1, cs1enum as CE, curriculum as CUR, sp1, ladder_live as L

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
    x = SC1.xcheck(W, src, n); r["xcheck"] = xsum(x)
    if not x.get("ok"): r["res"] = "cross-type false fit"; r["_x"] = x; return r
    v, a, w = fresh(n, src); r["fresh"] = [a, w]; r["fresh_valid"] = v
    r["res"] = "PASS" if (w == 0 and v >= 200 and a >= 200 and a >= 0.67 * v) else "fresh wrong/refuse"
    return r

def main():
    n = sys.argv[1]; t0 = time.time()
    clean = L.scan_clean_ladders()
    out = {"node": n, "pid": os.getpid()}
    if n not in clean:
        out["res"] = "not clean ladder"; print(json.dumps(out)); return
    ch = clean[n]["chain"]; dom = L._dom_for_chain(CE, n, ch)
    out["chain"] = ch; out["dom"] = dom
    src = CE.program_src(dom, list(ch))
    raw = four(n, src); x = raw.pop("_x", None)
    out["raw"] = raw
    if dom == "grid" and x is not None and "--guard" in sys.argv:
        import shadow
        g = shadow.emit(n, ch, x)
        if g is None:
            out["b1"] = {"applied": False}
        else:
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
            out["b1"] = b
    out["secs"] = round(time.time() - t0, 1)
    out["maxrss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    print(json.dumps(out), flush=True)

main()
