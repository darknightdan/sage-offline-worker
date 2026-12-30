"""GB-5 rival-abstain prototype (offline only, GitHub Actions).
Builds wrapper programs for 3 stuck v8 puzzles: target chain + parent-fit check on the train pairs.
  raw    : plain cs1enum program of the target chain (baseline)
  strict : answer only if NO listed parent/rival chain fits every train pair; else abstain (None)
  b2     : existing offline-worker/b2_check.py guard: abstain only if a rival fits every train pair AND predicts a different test answer
Runs the 4 unchanged live-gate checks (wq1.gate, wq1.shift_check, sc1.xcheck incl. lc5_xcheck, 300 fresh) and repeats
sc1.xcheck (+lc5) on 8 fixed salts. Never writes live files. Keeps every wrapper source in the output.
"""
import os, sys, json, time, random, hashlib, re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.environ.get("OUT_DIR", os.path.join(ROOT, "results"))
S = "/root/.sage"
sys.path.insert(0, S); sys.path.insert(0, S + "/tools"); sys.path.insert(0, os.path.join(ROOT, "offline-worker"))

TARGETS = {
    "list:cs1_7932fc68": {"rivals": ["list:cs1_736c388d", "list:cs1_32b48b4b"], "parent": "list:cs1_736c388d"},
    "list:cs1_919a9892": {"rivals": ["list:cs1_d548b44e"], "parent": "list:cs1_d548b44e"},
    "grid:cs1_74046013": {"rivals": ["grid:cs1_ddf74e81"], "parent": "grid:cs1_ddf74e81"},
}
SALTS = [("s%d" % i, hex(random.Random(8000 + i).getrandbits(48))) for i in range(8)]

def log(*a):
    print(*a, flush=True)

def main():
    n = sys.argv[1]
    cfg = TARGETS[n]
    safe = n.replace(":", "_")
    os.makedirs(OUT, exist_ok=True)
    import microloop as ML, wq1 as W, sc1 as SC1, cs1enum as CE, curriculum as CUR, sp1, cb1
    import b2_check as B2
    store = CUR.CS1.store(CUR.C)
    nodes = store["nodes"]
    for x in [n] + cfg["rivals"]:
        if x not in CUR.N:
            CUR.N[x] = CUR.CS1.cur_node(nodes[x])
    dom = nodes[n]["domain"]
    steps = list(nodes[n]["steps"])
    v5nodes = {x: {"domain": nodes[x]["domain"], "steps": list(nodes[x]["steps"])} for x in nodes}
    res = {"code_sha1": {f: hashlib.sha1(open(S + "/" + f, "rb").read()).hexdigest() for f in ("sc1.py", "wq1.py", "microloop.py", "cb1.py", "sp1.py", "cs1enum.py")}, "node": n, "domain": dom, "steps": steps, "rivals": cfg["rivals"],
           "rival_steps": {r: list(nodes[r]["steps"]) for r in cfg["rivals"]},
           "curriculum": CUR.C.get("cs1", {}).get("version"), "salts": SALTS, "variants": {}}

    def pvals_for_chain(d, ch):
        kinds = {CE.PKIND.get(o) for o in ch} - {None}
        return [None] if not kinds else list(CE.pvals(kinds.pop()))

    def emit_strict(rivals):
        base = CE.program_src(dom, steps)
        defined = set(steps); extra = []; rchains = []
        for rn in rivals:
            spec = v5nodes[rn]; rdom = spec["domain"]; rch = list(spec["steps"])
            for o in rch:
                if o not in defined:
                    extra.append(o); defined.add(o)
            rchains.append((rdom, rch, pvals_for_chain(rdom, rch)))
        parts = [base, "\n_candidate = solve\n"]
        for o in extra:
            parts.append(CE.OPSRC[o] + "\n")
        parts.append("_RF = {k: v for k, v in globals().items() if k in %r}\n" % (sorted(defined),))
        parts.append("_RIVALS = %r\n" % (rchains,))
        parts.append('''
def _run_rival(rdom, rch, x, p):
    for s in rch:
        try: x = _RF[s](x, p)
        except Exception: return None
        if x is None: return None
        if rdom == "arith" and abs(x) > 10 ** 9: return None
        if rdom in ("list", "nlist") and (len(x) > 60 or any(abs(v) > 10 ** 9 for v in x)): return None
    return x

def _rival_fits(task):
    # True if any rival chain reproduces every visible train pair (for some parameter)
    if "shown" in task:
        s = list(task["shown"])
        for rdom, rch, rps in _RIVALS:
            for p in rps:
                if all(_run_rival(rdom, rch, u, p) == v for u, v in zip(s, s[1:])):
                    return True
        return False
    tr = task["train"]
    for rdom, rch, rps in _RIVALS:
        for p in rps:
            if all(_run_rival(rdom, rch, u, p) == v for u, v in tr):
                return True
    return False

def solve(task):
    a = _candidate(task)
    if a is None:
        return None
    if _rival_fits(task):
        return None
    return a
''')
        return "".join(parts)

    raw = CE.program_src(dom, steps)
    variants = {"raw": raw, "strict": emit_strict(cfg["rivals"]), "b2": B2.emit_b2(dom, steps, cfg["rivals"], v5nodes)}
    if n == "list:cs1_7932fc68":
        variants["strict_parent_only"] = emit_strict([cfg["parent"]])
        variants["b2_parent_only"] = B2.emit_b2(dom, steps, [cfg["parent"]], v5nodes)
    if n == "list:cs1_919a9892":
        # follow-up: the parent-only wrappers still wrong-fit list:cs1_8056d46c on every salt; add that rival (and the other raw false-fit nodes)
        for tag, extra in (("plus_8056", ["list:cs1_8056d46c"]),
                           ("plus_all_false_fit", ["list:cs1_8056d46c", "list:cs1_9f8b01d7", "list:cs1_bb51262f", "list:cs1_8316e043"])):
            rv = cfg["rivals"] + extra
            for x in extra:
                if x not in CUR.N: CUR.N[x] = CUR.CS1.cur_node(nodes[x])
                v5nodes[x] = {"domain": nodes[x]["domain"], "steps": list(nodes[x]["steps"])}
            res.setdefault("extra_rivals", {})[tag] = {x: list(nodes[x]["steps"]) for x in rv}
            variants["strict_" + tag] = emit_strict(rv)
            variants["b2_" + tag] = B2.emit_b2(dom, steps, rv, v5nodes)

    def run(src, tasks):
        outs, err = sp1.run_prog(src, tasks)
        if outs is None or len(outs) != len(tasks):
            raise RuntimeError("run failed: %s" % err)
        return outs

    def classify(src, tasks):
        outs = run(src, tasks)
        a = w = ab = 0
        for t, o in zip(tasks, outs):
            if isinstance(o, dict) and "__err" in o: o = None
            if o is None:
                ab += 1; continue
            a += 1
            if not ML.score(t, sp1.norm(o, t["family"]))[0]: w += 1
        return {"n": len(tasks), "answered": a, "abstained": ab, "wrong": w}

    def shift_sets(node):
        # same generators as wq1.shift_check, with a fixed salt so variants see identical puzzles
        salt = 888000 + 4242
        fresh = W._gen(node, W.SHIFT_N, salt)
        d1 = W.pick_d(node)
        shift = W._gen(node, W.SHIFT_N, salt + 1, d1) if d1 else []
        return fresh, shift, d1

    def fresh300(node, src):
        rr = random.Random(101 + sum(map(ord, node))); ts = []
        for _ in range(1500):
            if len(ts) >= 300: break
            try: t, _, _ = CUR.gen_node(ML, node, rr.getrandbits(48), None)
            except Exception: t = None
            if t: ts.append(t)
        c = classify(src, ts); c["valid"] = len(ts)
        c["pass"] = bool(c["wrong"] == 0 and len(ts) >= 200 and c["answered"] >= 200 and c["answered"] >= 0.67 * len(ts))
        return c

    def xcheck_fixed(src, node):
        per = []
        for name, salt in SALTS:
            SC1._XCACHE_SALT = salt; SC1._XCACHE["key"] = None; SC1._XCACHE["batches"] = None
            W._LC5_XSALT = salt; W._LC5_XCACHE["key"] = None; W._LC5_XCACHE["batches"] = None
            t0 = time.time()
            x = SC1.xcheck(W, src, node)
            lc5 = x.get("lc5") or {}
            def _bad(d):
                m = re.search(r"wrong fits on \[(.*?)\]", str(d.get("why") or ""))
                return sorted(set(re.findall(r"'([^']+)'", m.group(1)))) if m else []
            row = {"salt": name, "ok": bool(x.get("ok")), "fits": x.get("fits"), "wrong": x.get("wrong"),
                   "tasks": x.get("tasks"), "bad": _bad(x),
                   "lc5_ok": lc5.get("ok"), "lc5_fits": lc5.get("fits"), "lc5_wrong": lc5.get("wrong"), "lc5_bad": _bad(lc5),
                   "why": x.get("why"), "secs": round(time.time() - t0, 1)}
            per.append(row)
            log("    xcheck", name, json.dumps(row))
        return per

    play = sp1.puzzles(n, "play", sp1.N_PLAY, salt=0)
    prove = sp1.puzzles(n, "prove", sp1.N_PROVE)
    sh_fresh, sh_shift, d1 = shift_sets(n)
    log(n, "domain", dom, "steps", steps, "rivals", res["rival_steps"], "shift d", d1, "sets", len(play), len(prove), len(sh_fresh), len(sh_shift))

    only = os.environ.get("ONLY_VARIANT")
    if only:
        variants = {only: variants[only]}
    for vn, src in variants.items():
        if src is None:
            res["variants"][vn] = {"res": "no source"}; continue
        t0 = time.time()
        v = {"sha1": hashlib.sha1(src.encode()).hexdigest(), "src_bytes": len(src)}
        open(os.path.join(OUT, "prog_%s_%s.py" % (safe, vn)), "w").write(src)
        log("==", n, vn, v["sha1"])
        g_ok, g = W.gate(n, src); v["gate_ok"] = bool(g_ok); v["gate"] = g
        v["play"] = classify(src, play); v["prove"] = classify(src, prove)
        s_ok, s = W.shift_check(n, src); v["shift_ok"] = bool(s_ok); v["shift"] = s
        v["shift_fresh_fixed"] = classify(src, sh_fresh); v["shift_shifted_fixed"] = classify(src, sh_shift)
        v["xcheck_8salts"] = xcheck_fixed(src, n)
        v["xcheck_8_ok"] = all(r["ok"] for r in v["xcheck_8salts"])
        v["false_fits_8salts"] = sum((r["wrong"] or 0) for r in v["xcheck_8salts"])
        v["lc5_false_fits_8salts"] = sum((r["lc5_wrong"] or 0) for r in v["xcheck_8salts"])
        bad = {}
        for r in v["xcheck_8salts"]:
            for b in r["bad"] + ["lc5:" + b for b in r["lc5_bad"]]:
                bad[b] = bad.get(b, 0) + 1
        v["false_fit_nodes_8salts"] = bad
        v["fresh300"] = fresh300(n, src)
        v["gates"] = {"gate": v["gate_ok"], "shift": v["shift_ok"], "xcheck_8salts": v["xcheck_8_ok"], "fresh300": v["fresh300"]["pass"]}
        v["all4_pass"] = all(v["gates"].values())
        v["secs"] = round(time.time() - t0, 1)
        res["variants"][vn] = v
        log("RESULT", n, vn, json.dumps({k: v[k] for k in ("gate_ok", "shift_ok", "xcheck_8_ok", "false_fits_8salts", "lc5_false_fits_8salts", "false_fit_nodes_8salts", "play", "prove", "shift_fresh_fixed", "shift_shifted_fixed", "fresh300", "gates", "all4_pass", "secs")}))

    # how often does the parent chain fit the target's own train pairs?
    par = cfg["parent"]; pdom = nodes[par]["domain"]; pch = list(nodes[par]["steps"])
    pps = pvals_for_chain(pdom, pch)
    def prun(x, p):
        for s in pch:
            try: x = CE.FNS[s](x, p)
            except Exception: return None
            if x is None: return None
            if pdom in ("list", "nlist") and (len(x) > 60 or any(abs(q) > 10 ** 9 for q in x)): return None
        return x
    def pfit(t):
        return any(all(prun(u, p) == v for u, v in t["train"]) for p in pps)
    rr = random.Random(101 + sum(map(ord, n))); ts = []
    for _ in range(1500):
        if len(ts) >= 300: break
        t, _, _ = CUR.gen_node(ML, n, rr.getrandbits(48), None)
        if t: ts.append(t)
    res["parent_fits_target_train"] = {"parent": par, "fresh300": [sum(pfit(t) for t in ts), len(ts)],
                                     "play": [sum(pfit(t) for t in play), len(play)], "prove": [sum(pfit(t) for t in prove), len(prove)]}
    log("PARENT_FIT", n, json.dumps(res["parent_fits_target_train"]))
    with open(os.path.join(OUT, "rival_%s.json" % safe), "w") as f:
        json.dump(res, f, indent=1, default=str)

if __name__ == "__main__":
    main()
