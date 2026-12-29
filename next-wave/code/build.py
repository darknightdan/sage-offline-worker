"""cs1 build: generate + validate + calibrate + freeze a versioned, model-independent curriculum (AUDIT 7.92). $0, no LLM, no live state.
usage: python3 build.py OUTDIR [--quick]    (writes OUTDIR/{manifest.json,nodes.json,report.json,suites/*.json.gz})"""
import os, sys, json, time, gzip, random, hashlib, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cs1lib as L
OUT = sys.argv[1]; QUICK = "--quick" in sys.argv
N_PROOF, N_SHIFT, N_PANEL, N_REF = (40, 40, 10, 20) if QUICK else (200, 200, 30, 50)
PER_LEVEL = 4 if QUICK else 16; HOLD_FRAC = 0.2
PER_LIVE = 4 if QUICK else 32   # stage-1 live families (grid, arith/seq) get a deeper reserve (AUDIT 7.92 R_min 60 after the first fill)
LADDER_CHAINS = set()   # exclude the mem/ladder experiment chains (keeps those experiments clean)
try:
    sys.path.insert(0, "/root/grok-tmp/llm"); import ladder as LAD
    for coin in (0, 1):
        for n, sp in LAD.build(coin)[0].items():
            if len(sp["steps"]) >= 2: LADDER_CHAINS.add(tuple(sp["steps"]))   # singles are shared primitives
except Exception as e: print("ladder exclusion unavailable:", e)
EXT1 = []
try: EXT1 = [p["steps"] for p in json.load(open("/root/.sage/ext1/pool.json"))["pool"] if p["level"] == 2]
except Exception: pass
FP = {}   # fingerprint -> node (dedupe across everything built)
SHORT = {}  # dom -> {fingerprint: shortest depth} over ALL chains of depth <= 3 (irreducibility check)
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
    if len(steps) >= 4:
        for i in range(len(steps)):
            for j in range(i, len(steps)):
                sub = steps[:i] + steps[j + 1:]
                if sub and L.pk(dom, sub) != "BAD" and L.fingerprint(dom, sub) == fp: return "equals sub-chain " + ">".join(sub)
    return None
def seeds_for(dom, steps, salt, n, shifted):
    out, hs, s = [], [], 0; base = int(hashlib.sha1(("%s|%s" % (salt, "|".join(steps))).encode()).hexdigest()[:12], 16)
    attempts = 0
    while len(out) < n and attempts < n * 4:
        sd = base + s; s += 1; attempts += 1; t = L.gen(dom, steps, sd, shifted)
        if t: out.append(sd); hs.append(L.task_hash(t))
    return out, hs, attempts
def validate(dom, steps):
    r = {"dom": dom, "steps": steps, "depth": len(steps), "ok": False}
    if L.pk(dom, steps) == "BAD": r["why"] = "two param kinds"; return r
    if tuple(steps) in LADDER_CHAINS: r["why"] = "ladder experiment chain"; return r
    if dom == "grid" and len(set(steps)) < 4: r["why"] = "grid op set < 4 (held-out 3-op sets)"; return r
    rd = reducible(dom, steps)
    if rd: r["why"] = "reducible: " + rd; return r
    fp = L.fingerprint(dom, steps)
    if fp in FP: r["why"] = "extensionally equal to " + FP[fp]; return r
    t0 = time.time()
    ps, ph, pa = seeds_for(dom, steps, "proof", N_PROOF, False)
    if len(ps) < N_PROOF: r["why"] = "generator yield %d/%d in %d attempts" % (len(ps), N_PROOF, pa); return r
    ss, sh, sa = seeds_for(dom, steps, "shift", N_SHIFT, True)
    if len(ss) < N_SHIFT: r["why"] = "shift generator yield %d/%d" % (len(ss), N_SHIFT); return r
    r["yield"] = {"proof": round(len(ps) / pa, 3), "shift": round(len(ss) / sa, 3)}
    if min(r["yield"].values()) < 0.25: r["why"] = "yield below 25%% %s" % r["yield"]; return r
    r["distinct"] = {"proof": len(set(ph)), "shift": len(set(sh))}
    if min(r["distinct"].values()) < 0.975 * N_PROOF: r["why"] = "too few distinct tasks %s" % r["distinct"]; return r
    # discriminability (independent, wider rival set) on every proof + shift task; must be 0
    riv = L.rivals(dom, steps, extra_seed="check", n_rand=40); amb = {"proof": 0, "shift": 0}
    for key, sl, shf in (("proof", ps, False), ("shift", ss, True)):
        for sd in sl:
            t = L.gen(dom, steps, sd, shf)
            if L.ambiguous(dom, steps, t, riv, t.get("_cols")): amb[key] += 1
    r["ambiguous"] = amb
    if sum(amb.values()): r["why"] = "discriminability flags %s" % amb; return r
    # reference solver + determinism
    ref = sum(1 for sd in ps[:N_REF] if (lambda t: L.ref_solve(dom, steps, t) == t["answer"])(L.gen(dom, steps, sd, False)))
    det = all(L.task_hash(L.gen(dom, steps, sd, False)) == h for sd, h in zip(ps[:10], ph[:10]))
    r["ref"] = ref; r["determinism"] = det
    if ref < N_REF or not det: r["why"] = "ref %d/%d det %s" % (ref, N_REF, det); return r
    r["calib"] = calibrate(dom, steps, ps[:5])
    r.update(ok=True, fp=fp, sec=round(time.time() - t0, 1), suites={"proof": {"seeds": ps, "sha": hashlib.sha1("".join(ph).encode()).hexdigest()[:16]},
             "shift": {"seeds": ss, "sha": hashlib.sha1("".join(sh).encode()).hexdigest()[:16]}})
    FP[fp] = L.node_id(dom, steps); return r
def calibrate(dom, steps, seeds, cap=20000):
    """$0 difficulty proxy: evals a blind enumerator (all chains over the domain's ops, depth 1..depth, all params) needs before a chain fits the
    train pairs AND answers the test; capped. Higher = harder. Not a model-accuracy prediction (the live 60-85% band does that online)."""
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
def single(dom, op): return L.node_id(dom, [op])
nodes, report = {}, {}
def add(dom, steps, level, prereqs):
    r = validate(dom, steps); report[L.node_id(dom, steps)] = r
    if not r["ok"]: return None
    n = L.node_id(dom, steps)
    nodes[n] = {"id": n, "domain": dom, "family": L.FAMILY[dom], "steps": steps, "level": level, "depth": len(steps), "prereqs": prereqs, "pk": L.pk(dom, steps),
                "calib": r["calib"], "suites": r["suites"], "heldout": False}
    print("OK  %-22s L%d %-55s %5.1fs calib=%s" % (n, level, ">".join(steps), r["sec"], r["calib"]["enum_evals_median"]), flush=True); return n
def pick_holdout(ids, rng):
    k = int(round(HOLD_FRAC * len(ids))); h = set(rng.sample(ids, k)) if k else set()
    for n in h: nodes[n]["heldout"] = True
    return [n for n in ids if n not in h]
rng = random.Random(20261110)
t_start = time.time()
for dom in ["list", "nlist", "str", "arith"]:
    ops = list(L.OPS[dom]); lvl0 = [n for n in (add(dom, [op], 0, []) for op in ops) if n]   # L0 never held out (they are prerequisites)
    parents = [nodes[n] for n in lvl0]
    for level in (1, 2, 3):
        cands = []
        for p in parents:
            for op in ops:
                if op == p["steps"][-1]: continue
                cands.append(p["steps"] + [op])
        rng.shuffle(cands); got = []
        for st in cands:
            if len(got) >= (PER_LIVE if dom == "arith" else PER_LEVEL): break
            pre = [L.node_id(dom, st[:-1])] + ([single(dom, st[-1])] if level >= 1 else [])
            if any(q not in nodes for q in pre): continue
            n = add(dom, st, level, sorted(set(pre)))
            if n: got.append(n)
        train = pick_holdout(got, rng); parents = [nodes[n] for n in train]
        print("== %s L%d: %d valid (%d held out)" % (dom, level, len(got), len(got) - len(train)), flush=True)
dom = "grid"; ops = list(L.OPS[dom]); parents = None
for level, depth in ((4, 4), (5, 5), (6, 6), (7, 7)):
    cands = []
    if depth == 4:
        cands = [list(s) for s in EXT1]
        r2 = random.Random(7)
        while len(cands) < 200:
            ch = [r2.choice(ops)]
            while len(ch) < 4: o = r2.choice(ops); ch += [o] if o != ch[-1] else []
            cands.append(ch)
    else:
        for p in parents:
            for op in ops:
                if op != p["steps"][-1]: cands.append(p["steps"] + [op])
        rng.shuffle(cands)
    got = []
    for st in cands:
        if len(got) >= PER_LIVE: break
        if L.node_id(dom, st) in report: continue
        pre = [] if depth == 4 else [L.node_id(dom, st[:-1])]
        if any(q not in nodes for q in pre): continue
        n = add(dom, st, level, pre)
        if n: got.append(n)
    train = pick_holdout(got, rng); parents = [nodes[n] for n in train]
    print("== grid L%d: %d valid (%d held out)" % (level, len(got), len(got) - len(train)), flush=True)
# frozen held-out panels (materialized tasks, so a replay never depends on RNG details)
os.makedirs(OUT + "/suites", exist_ok=True)
for n, nd in nodes.items():
    pan = []; s = 0; base = int(hashlib.sha1(("panel|" + n).encode()).hexdigest()[:12], 16)
    while len(pan) < N_PANEL and s < N_PANEL * 4:
        t = L.gen(nd["domain"], nd["steps"], base + s, False); s += 1
        if t: pan.append(L.public(t))
    with gzip.open(OUT + "/suites/%s.panel.json.gz" % n.replace(":", "_"), "wt") as f: json.dump(pan, f)
    nd["panel"] = {"file": "suites/%s.panel.json.gz" % n.replace(":", "_"), "n": len(pan), "sha": hashlib.sha1("".join(L.task_hash(t) for t in pan).encode()).hexdigest()[:16]}
# order: level, then calibrated difficulty, domains interleaved
order = sorted(nodes, key=lambda n: (nodes[n]["level"] if nodes[n]["domain"] != "grid" else nodes[n]["level"] - 3, nodes[n]["calib"]["enum_evals_median"], n))
code = {f: hashlib.sha1(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb").read()).hexdigest() for f in ("cs1lib.py", "curgen.py", "build.py")}
man = {"version": os.path.basename(OUT.rstrip("/")), "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "quick": QUICK, "code_sha1": code, "lib": L.VERSION_LIB,
       "counts": {"nodes": len(nodes), "heldout": sum(v["heldout"] for v in nodes.values()), "trainable": sum(not v["heldout"] for v in nodes.values()),
                  "by_domain_level": {"%s:L%d" % (v["domain"], v["level"]): sum(1 for w in nodes.values() if (w["domain"], w["level"]) == (v["domain"], v["level"])) for v in nodes.values()},
                  "rejected": sum(1 for r in report.values() if not r["ok"])},
       "suite_sizes": {"proof": N_PROOF, "shift": N_SHIFT, "panel": N_PANEL, "ref": N_REF}, "order": order, "build_sec": round(time.time() - t_start)}
json.dump(nodes, open(OUT + "/nodes.json", "w"), indent=1); json.dump(report, open(OUT + "/report.json", "w"), indent=1)
man["nodes_sha1"] = hashlib.sha1(open(OUT + "/nodes.json", "rb").read()).hexdigest(); json.dump(man, open(OUT + "/manifest.json", "w"), indent=1)
print(json.dumps(man["counts"], indent=1))
