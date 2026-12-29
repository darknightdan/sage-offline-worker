"""cs1 v2 = v1 (byte-identical node records) + deeper levels (Grok 2026-11-20, AUDIT TRK1.2). $0, no LLM, no live state, deterministic.
usage: python3 build_ext.py V1DIR OUTDIR [--quick] [--jobs N]
Same generator library (cs1lib.py, unchanged from v1) and the same validation as build.py (AUDIT 7.92 bars), plus:
- new levels: grid L8-L11 (chain depth 8-11), list/nlist/str L4-L8 (depth 5-9), arith L4-L7 (depth 5-8); each level extends the TRAINABLE rungs of the level below
  by one op (grid: prereq = parent; others: prereqs = parent + the single of the new op), exactly as build.py does for v1;
- 20% of each new level held out (never trained), same rule as v1; dedupe by extensional fingerprint against ALL v1 + new nodes;
- verify stage (TRK1.2): every new node regenerates 1,000 fresh tasks (seeds disjoint from its suites) and each must have a unique answer under the
  node's params (ref solver), equal to the stored answer, 0 ambiguity against the wide rival set, and no task hash shared with any held-out panel."""
import os, sys, json, time, gzip, random, hashlib, itertools, importlib.util
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import cs1lib as L
V1, OUT = sys.argv[1], sys.argv[2]; QUICK = "--quick" in sys.argv
JOBS = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else os.cpu_count()
_bp = importlib.util.spec_from_file_location("cs1build", os.path.join(HERE, "build.py"))
N_PROOF, N_SHIFT, N_PANEL, N_REF = (40, 40, 10, 20) if QUICK else (200, 200, 30, 50)
N_VERIFY = 100 if QUICK else 1000
HOLD_FRAC = 0.2
PLAN = {"grid": [(8, 8), (9, 9), (10, 10), (11, 11)], "list": [(4, 5), (5, 6), (6, 7), (7, 8), (8, 9)], "nlist": [(4, 5), (5, 6), (6, 7), (7, 8), (8, 9)],
        "str": [(4, 5), (5, 6), (6, 7), (7, 8), (8, 9)], "arith": [(4, 5), (5, 6), (6, 7), (7, 8)]}
PER = {"grid": 8 if QUICK else 64}; PER_OTHER = 6 if QUICK else 64
LADDER_CHAINS = set()
try:
    sys.path.insert(0, os.environ.get("LADDER_DIR", "/root/grok-tmp/llm")); import ladder as LAD
    for coin in (0, 1):
        for n, sp in LAD.build(coin)[0].items():
            if len(sp["steps"]) >= 2: LADDER_CHAINS.add(tuple(sp["steps"]))
except Exception as e: print("ladder exclusion unavailable:", e)
SHORT = {}
def short(dom):
    if dom not in SHORT:
        m = {}
        for d in (1, 2, 3):
            for ch in itertools.product(list(L.OPS[dom]), repeat=d):
                if L.pk(dom, list(ch)) == "BAD": continue
                m.setdefault(L.fingerprint(dom, list(ch)), d)
        SHORT[dom] = m
    return SHORT[dom]
def reducible(dom, steps):
    fp = L.fingerprint(dom, steps); d = short(dom).get(fp)
    if d is not None and d < len(steps): return "equals a depth-%d chain" % d
    for i in range(len(steps)):
        for j in range(i, len(steps)):
            sub = steps[:i] + steps[j + 1:]
            if sub and L.pk(dom, sub) != "BAD" and L.fingerprint(dom, sub) == fp: return "equals sub-chain " + ">".join(sub)
    return None
def seeds_for(dom, steps, salt, n, shifted):
    out, hs, s = [], [], 0; base = int(hashlib.sha1(("%s|%s" % (salt, "|".join(steps))).encode()).hexdigest()[:12], 16); attempts = 0
    while len(out) < n and attempts < n * 4:
        sd = base + s; s += 1; attempts += 1; t = L.gen(dom, steps, sd, shifted)
        if t: out.append(sd); hs.append(L.task_hash(t))
        if attempts >= 40 and len(out) < 0.25 * attempts: break   # TRK1.2: deterministic early reject (the 25% yield bar would reject it anyway; saves hours)
    return out, hs, attempts
def calibrate(dom, steps, seeds, cap=20000):   # identical to build.py
    ops = list(L.OPS[dom]); res = []
    for sd in seeds:
        t = L.gen(dom, steps, sd, False); n = 0; found = None
        for d in range(1, len(steps) + 1):
            for ch in itertools.product(ops, repeat=d):
                ch = list(ch)
                if L.pk(dom, ch) == "BAD": continue
                for q in L.params(dom, ch, t.get("_cols")):
                    n += 1
                    if dom == "arith":
                        x = t["shown"][0]; seq = [x]
                        for _ in range(9):
                            x = L.run(dom, ch, x, None)
                            if x is None: break
                            seq.append(x)
                        if seq == t["shown"] + t["answer"]: found = n
                    elif all(L.run(dom, ch, a, q) == b for a, b in t["train"]) and L.run(dom, ch, t["test_in"], q) == t["answer"]: found = n
                    if found or n >= cap: break
                if found or n >= cap: break
            if found or n >= cap: break
        res.append(found or cap)
    res.sort(); return {"enum_evals_median": res[len(res) // 2], "capped": sum(1 for x in res if x >= cap), "cap": cap}
def validate(a):
    """build.py validate() bars (pure; the fingerprint dedupe is done by the caller in candidate order)."""
    dom, steps = a; r = {"dom": dom, "steps": steps, "depth": len(steps), "ok": False}
    try:
        if L.pk(dom, steps) == "BAD": r["why"] = "two param kinds"; return r
        if tuple(steps) in LADDER_CHAINS: r["why"] = "ladder experiment chain"; return r
        if dom == "grid" and len(set(steps)) < 4: r["why"] = "grid op set < 4 (held-out 3-op sets)"; return r
        rd = reducible(dom, steps)
        if rd: r["why"] = "reducible: " + rd; return r
        r["fp"] = L.fingerprint(dom, steps); t0 = time.time()
        ps, ph, pa = seeds_for(dom, steps, "proof", N_PROOF, False)
        if len(ps) < N_PROOF: r["why"] = "generator yield %d/%d in %d attempts" % (len(ps), N_PROOF, pa); return r
        ss, sh, sa = seeds_for(dom, steps, "shift", N_SHIFT, True)
        if len(ss) < N_SHIFT: r["why"] = "shift generator yield %d/%d" % (len(ss), N_SHIFT); return r
        r["yield"] = {"proof": round(len(ps) / pa, 3), "shift": round(len(ss) / sa, 3)}
        if min(r["yield"].values()) < 0.25: r["why"] = "yield below 25%% %s" % r["yield"]; return r
        r["distinct"] = {"proof": len(set(ph)), "shift": len(set(sh))}
        if min(r["distinct"].values()) < 0.975 * N_PROOF: r["why"] = "too few distinct tasks %s" % r["distinct"]; return r
        riv = L.rivals(dom, steps, extra_seed="check", n_rand=40); amb = {"proof": 0, "shift": 0}
        for key, sl, shf in (("proof", ps, False), ("shift", ss, True)):
            for sd in sl:
                t = L.gen(dom, steps, sd, shf)
                if L.ambiguous(dom, steps, t, riv, t.get("_cols")): amb[key] += 1
        r["ambiguous"] = amb
        if sum(amb.values()): r["why"] = "discriminability flags %s" % amb; return r
        ref = sum(1 for sd in ps[:N_REF] if (lambda t: L.ref_solve(dom, steps, t) == t["answer"])(L.gen(dom, steps, sd, False)))
        det = all(L.task_hash(L.gen(dom, steps, sd, False)) == h for sd, h in zip(ps[:10], ph[:10]))
        r["ref"] = ref; r["determinism"] = det
        if ref < N_REF or not det: r["why"] = "ref %d/%d det %s" % (ref, N_REF, det); return r
        r["calib"] = calibrate(dom, steps, ps[:5])
        r.update(ok=True, sec=round(time.time() - t0, 1), suites={"proof": {"seeds": ps, "sha": hashlib.sha1("".join(ph).encode()).hexdigest()[:16]},
                 "shift": {"seeds": ss, "sha": hashlib.sha1("".join(sh).encode()).hexdigest()[:16]}})
    except Exception as x: r["why"] = "error %s: %s" % (type(x).__name__, x)
    return r
def verify(a):
    """TRK1.2 verify stage: N_VERIFY fresh tasks (seed salt 'verify', disjoint from suites); unique answer == stored answer; 0 ambiguity; hashes."""
    dom, steps, used = a; used = set(used); riv = L.rivals(dom, steps, extra_seed="verify", n_rand=40)
    base = int(hashlib.sha1(("verify|" + "|".join(steps)).encode()).hexdigest()[:12], 16); n = s = bad = amb = 0; hs = []
    while n < N_VERIFY and s < N_VERIFY * 4:
        sd = base + s; s += 1
        if sd in used: continue
        t = L.gen(dom, steps, sd, n % 4 == 3)   # 1 in 4 from the shifted sampler
        if not t: continue
        n += 1; hs.append(L.task_hash(t))
        if L.ref_solve(dom, steps, t) != t["answer"]: bad += 1
        if L.ambiguous(dom, steps, t, riv, t.get("_cols")): amb += 1
    return {"n": n, "bad": bad, "amb": amb, "hashes": hs}
def single(dom, op): return L.node_id(dom, [op])
def main():
    v1 = json.load(open(V1 + "/nodes.json")); man1 = json.load(open(V1 + "/manifest.json"))
    nodes = dict(v1); report = {}; FP = {}
    for n, nd in v1.items(): FP[L.fingerprint(nd["domain"], nd["steps"])] = n
    rng = random.Random(20261120); t_start = time.time(); levels = {}
    pool = ProcessPoolExecutor(JOBS)
    for dom, plan in PLAN.items():
        ops = list(L.OPS[dom]); top = max(nd["level"] for nd in v1.values() if nd["domain"] == dom and not (nd.get("bridge") or nd.get("ir1")))
        parents = [nd for n in man1["order"] if n in v1 for nd in [v1[n]] if nd["domain"] == dom and nd["level"] == top and not nd["heldout"]]
        for level, depth in plan:
            cands = [p["steps"] + [op] for p in parents for op in ops if op != p["steps"][-1]]
            rng.shuffle(cands); got = []; want = PER.get(dom, PER_OTHER); i = 0
            while len(got) < want and i < len(cands):
                batch = [c for c in cands[i:i + JOBS * 4] if L.node_id(dom, c) not in nodes and L.node_id(dom, c) not in report]; i += JOBS * 4
                print("   %s L%d: %d/%d valid, %d/%d candidates, %.0fs" % (dom, level, len(got), want, i, len(cands), time.time() - t_start), flush=True)
                for st, r in zip(batch, pool.map(validate, [(dom, c) for c in batch])):
                    if len(got) >= want: break
                    n = L.node_id(dom, st)
                    if n in nodes or n in report: continue
                    if r["ok"] and r["fp"] in FP: r = dict(r, ok=False, why="extensionally equal to " + FP[r["fp"]])
                    report[n] = {k: v for k, v in r.items() if k != "suites"}
                    if not r["ok"]: continue
                    pre = [L.node_id(dom, st[:-1])] + ([] if dom == "grid" else [single(dom, st[-1])])
                    if any(q not in nodes for q in pre): report[n].update(ok=False, why="prereq missing"); continue
                    FP[r["fp"]] = n
                    nodes[n] = {"id": n, "domain": dom, "family": L.FAMILY[dom], "steps": st, "level": level, "depth": len(st), "prereqs": sorted(set(pre)),
                                "pk": L.pk(dom, st), "calib": r["calib"], "suites": r["suites"], "heldout": False}
                    got.append(n)
            k = int(round(HOLD_FRAC * len(got))); h = set(rng.sample(got, k)) if k else set()
            for n in h: nodes[n]["heldout"] = True
            parents = [nodes[n] for n in got if n not in h]; levels["%s:L%d" % (dom, level)] = {"valid": len(got), "heldout": len(h), "tried": i}
            print("== %s L%d (depth %d): %d valid (%d held out), %d candidates tried, %.0fs" % (dom, level, depth, len(got), len(h), min(i, len(cands)), time.time() - t_start), flush=True)
            if not parents: break
    new = [n for n in nodes if n not in v1]
    # panels: v1 panels are copied by the installer; new held-out/trainable panels are materialized like build.py
    os.makedirs(OUT + "/suites", exist_ok=True)
    for n in new:
        nd = nodes[n]; pan = []; s = 0; base = int(hashlib.sha1(("panel|" + n).encode()).hexdigest()[:12], 16)
        while len(pan) < N_PANEL and s < N_PANEL * 4:
            t = L.gen(nd["domain"], nd["steps"], base + s, False); s += 1
            if t: pan.append(L.public(t))
        with gzip.open(OUT + "/suites/%s.panel.json.gz" % n.replace(":", "_"), "wt") as f: json.dump(pan, f)
        nd["panel"] = {"file": "suites/%s.panel.json.gz" % n.replace(":", "_"), "n": len(pan), "sha": hashlib.sha1("".join(L.task_hash(t) for t in pan).encode()).hexdigest()[:16]}
    # verify stage
    held_hash = set()
    for n, nd in nodes.items():
        if nd["heldout"]:
            p = os.path.join(OUT if n in new else V1, nd["panel"]["file"])
            try: held_hash |= {L.task_hash(t) for t in json.load(gzip.open(p, "rt"))}
            except OSError: pass
    ver = {}; args = [(nodes[n]["domain"], nodes[n]["steps"], nodes[n]["suites"]["proof"]["seeds"] + nodes[n]["suites"]["shift"]["seeds"]) for n in new]
    for n, v in zip(new, pool.map(verify, args, chunksize=1)):
        ov = 0 if nodes[n]["heldout"] else len(set(v["hashes"]) & held_hash)
        ver[n] = {"n": v["n"], "bad": v["bad"], "amb": v["amb"], "heldout_overlap": ov}
    fail = {n: v for n, v in ver.items() if v["n"] < N_VERIFY or v["bad"] or v["amb"] or v["heldout_overlap"]}
    print("verify: %d nodes, %d tasks, failures %d" % (len(ver), sum(v["n"] for v in ver.values()), len(fail)), flush=True)
    for n in fail: report[n] = dict(report.get(n, {}), ok=False, why="verify %s" % fail[n]); nodes.pop(n)   # dropped (kept in report)
    # children of a dropped node lose a prereq -> drop them too (iterate)
    ch = True
    while ch:
        ch = False
        for n in [n for n in nodes if n not in v1]:
            if any(p not in nodes for p in nodes[n]["prereqs"]): report[n] = dict(report.get(n, {}), ok=False, why="prereq dropped"); nodes.pop(n); ch = True
    order = sorted(nodes, key=lambda n: (nodes[n]["level"] if nodes[n]["domain"] != "grid" else nodes[n]["level"] - 3, nodes[n]["calib"]["enum_evals_median"], n))
    code = {f: hashlib.sha1(open(os.path.join(HERE, f), "rb").read()).hexdigest() for f in ("cs1lib.py", "curgen.py", "build.py", "build_ext.py")}
    man = {"version": os.path.basename(OUT.rstrip("/")), "base": man1["version"], "base_nodes_sha1": man1["nodes_sha1"], "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "quick": QUICK, "code_sha1": code, "lib": L.VERSION_LIB,
           "counts": {"nodes": len(nodes), "new": len([n for n in nodes if n not in v1]), "heldout": sum(v["heldout"] for v in nodes.values()), "trainable": sum(not v["heldout"] for v in nodes.values()),
                      "by_domain_level": {k: sum(1 for w in nodes.values() if "%s:L%d" % (w["domain"], w["level"]) == k) for k in sorted({"%s:L%d" % (v["domain"], v["level"]) for v in nodes.values()})},
                      "new_levels": levels, "rejected_new": sum(1 for r in report.values() if not r["ok"])},
           "verify": {"n_per_node": N_VERIFY, "nodes": len(ver), "failures": len(fail)},
           "suite_sizes": {"proof": N_PROOF, "shift": N_SHIFT, "panel": N_PANEL, "ref": N_REF}, "order": order, "build_sec": round(time.time() - t_start)}
    json.dump(nodes, open(OUT + "/nodes.json", "w"), indent=1); json.dump({"new": report, "verify": ver}, open(OUT + "/report_ext.json", "w"), indent=1)
    man["nodes_sha1"] = hashlib.sha1(open(OUT + "/nodes.json", "rb").read()).hexdigest(); json.dump(man, open(OUT + "/manifest.json", "w"), indent=1)
    print(json.dumps(man["counts"], indent=1))
if __name__ == "__main__": main()
