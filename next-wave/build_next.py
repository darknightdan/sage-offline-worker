"""build_next (GB-72): generic generalization-first next-wave builder, vN -> vN+1 (derived from build_ext8, GB-71).
WAVE = --wave vK (the version being built). Plan quotas come from --plan plan.json ({"domain": [[level, depth, target_valid], ...]}).
Strict superset of the base wave (all existing base nodes byte-identical, all existing held-out nodes untouched).
Strict superset of v7 (all existing v7 nodes byte-identical, all existing held-out nodes untouched).
Targets mid-depth reusable building blocks (L1-L6 for list/nlist/str/arith; L4-L8 for grid),
prioritizing uncovered/low-count op-pairs, under-represented primitives, and balanced parent branching
(strictly from trainable nodes only — zero held-out inspection or leakage).
Same cs1lib.py, same AUDIT 7.92 validation bars, same 20% held-out split, same TRK1.2 1,000-task verify stage.
usage: python3 build_next.py BASEDIR OUTDIR --wave vK [--plan plan.json] [--quick] [--jobs N]
"""
import os, sys, re, json, time, gzip, random, hashlib, itertools, collections, statistics
from concurrent.futures import ProcessPoolExecutor

CODE_DIR = os.environ.get("CODE_DIR", "/workspace/gb58/v6_build/code")
sys.path.insert(0, CODE_DIR)
import cs1lib as L

V1, OUT = sys.argv[1], sys.argv[2]
def _arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default
WAVE = _arg("--wave")
assert WAVE and re.fullmatch(r"v[0-9]+", WAVE), "--wave vK required"
PLAN_FILE = _arg("--plan")
QUICK = "--quick" in sys.argv
JOBS = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else os.cpu_count()
N_PROOF, N_SHIFT, N_PANEL, N_REF = (40, 40, 10, 20) if QUICK else (200, 200, 30, 50)
N_VERIFY = 100 if QUICK else 1000
HOLD_FRAC = 0.2

# (level, depth, target_valid_count)
PLAN = {
    "list":  [(1,2,24), (2,3,60), (3,4,70), (4,5,70), (5,6,65), (6,7,60)],
    "nlist": [(1,2,20), (2,3,60), (3,4,70), (4,5,65), (5,6,65), (6,7,55)],
    "str":   [(1,2,20), (2,3,50), (3,4,55), (4,5,50), (5,6,45), (6,7,40)],
    "grid":  [(4,4,60), (5,5,70), (6,6,70), (7,7,70), (8,8,60)],
    "arith": [(1,2,10), (2,3,15), (3,4,20), (4,5,20), (5,6,20), (6,7,15)],
}
if PLAN_FILE:
    PLAN = {d: [tuple(int(x) for x in t) for t in v] for d, v in json.load(open(PLAN_FILE)).items() if v}
if QUICK:
    PLAN = {d: [(l, dep, max(3, w // 10)) for l, dep, w in v] for d, v in PLAN.items()}

LADDER_CHAINS = set()
sys.path.insert(0, os.environ.get("LADDER_DIR", "/workspace/gb58/v6_build"))
import ladder as LAD
for coin in (0, 1):
    for n, sp in LAD.build(coin)[0].items():
        if len(sp["steps"]) >= 2:
            LADDER_CHAINS.add(tuple(sp["steps"]))

SHORT = {}
def short(dom):
    if dom not in SHORT:
        m = {}
        for d in (1, 2, 3):
            for ch in itertools.product(list(L.OPS[dom]), repeat=d):
                if L.pk(dom, list(ch)) == "BAD":
                    continue
                m.setdefault(L.fingerprint(dom, list(ch)), d)
        SHORT[dom] = m
    return SHORT[dom]

MINDEP = {}
def _probes(dom):
    rng = random.Random("fp|" + dom); out = []
    for i in range(16):
        if dom == "arith": x = rng.randint(1, 999)
        elif dom == "grid": x = L.CG.S("rand")(rng, [1, 2, 3], False)
        else: x = L._sampler(dom, ["l_dedupe"] if (dom == "list" and i % 2) else ["s_dedup"] if (dom == "str" and i % 3 == 0) else [])(rng, [1, 2, 3], i % 2 == 1)
        out.append(x)
    return out

def _fph(state):
    return hashlib.sha1("|".join(json.dumps([o]) for o in state).encode()).hexdigest()[:16]

def mindepth(dom, maxd):
    if dom in MINDEP and MINDEP[dom][0] >= maxd:
        return MINDEP[dom][1]
    st0 = tuple(_probes(dom)); tab = {_fph(st0): 0}; front = {st0}; seen = {json.dumps(st0)}
    for d in range(1, maxd + 1):
        nxt = set()
        for st in front:
            for op in L.OPS[dom]:
                new = []
                for o in st:
                    if o is None: new.append(None); continue
                    new.append(L.run(dom, [op], o, 2))
                new = tuple(new); k = json.dumps(new)
                if k in seen: continue
                seen.add(k); h = _fph(new)
                if h not in tab: tab[h] = d
                nxt.add(new)
        front = nxt
    MINDEP[dom] = (maxd, tab)
    return tab

def reducible(dom, steps):
    fp = L.fingerprint(dom, steps)
    if dom == "str":
        d = mindepth(dom, len(steps) - 1).get(fp)
        if d is not None and d < len(steps):
            return "equals a depth-%d chain (strict)" % d
    d = short(dom).get(fp)
    if d is not None and d < len(steps):
        return "equals a depth-%d chain" % d
    for i in range(len(steps)):
        for j in range(i, len(steps)):
            sub = steps[:i] + steps[j + 1:]
            if sub and L.pk(dom, sub) != "BAD" and L.fingerprint(dom, sub) == fp:
                return "equals sub-chain " + ">".join(sub)
    return None

def seeds_for(dom, steps, salt, n, shifted):
    out, hs, s = [], [], 0
    base = int(hashlib.sha1(("%s|%s" % (salt, "|".join(steps))).encode()).hexdigest()[:12], 16)
    attempts = 0
    while len(out) < n and attempts < n * 4:
        sd = base + s; s += 1; attempts += 1
        t = L.gen(dom, steps, sd, shifted)
        if t: out.append(sd); hs.append(L.task_hash(t))
        if attempts >= 40 and len(out) < 0.25 * attempts: break
    return out, hs, attempts

def calibrate(dom, steps, seeds, cap=20000):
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
    res.sort()
    return {"enum_evals_median": res[len(res) // 2], "capped": sum(1 for x in res if x >= cap), "cap": cap}

def validate(a):
    dom, steps = a; r = {"domain": dom, "steps": steps, "ok": False}
    try:
        if tuple(steps) in LADDER_CHAINS: r["why"] = "ladder exclusion"; return r
        if L.pk(dom, steps) == "BAD": r["why"] = "two param kinds"; return r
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
        r.update(ok=True, sec=round(time.time() - t0, 1),
                 suites={"proof": {"seeds": ps, "sha": hashlib.sha1("".join(ph).encode()).hexdigest()[:16]},
                         "shift": {"seeds": ss, "sha": hashlib.sha1("".join(sh).encode()).hexdigest()[:16]}})
    except Exception as x:
        r["why"] = "error %s: %s" % (type(x).__name__, x)
    return r

def verify(a):
    dom, steps, used = a; used = set(used); riv = L.rivals(dom, steps, extra_seed="verify", n_rand=40)
    base = 2**55 + int(hashlib.sha1((WAVE + "verify|" + "|".join(steps)).encode()).hexdigest()[:12], 16)
    n = s = bad = amb = 0; hs = []
    while n < N_VERIFY and s < N_VERIFY * 4:
        sd = base + s; s += 1
        if sd in used: continue
        t = L.gen(dom, steps, sd, n % 4 == 3)
        if not t: continue
        n += 1; hs.append(L.task_hash(t))
        if L.ref_solve(dom, steps, t) != t["answer"]: bad += 1
        if L.ambiguous(dom, steps, t, riv, t.get("_cols")): amb += 1
    return {"n": n, "bad": bad, "amb": amb, "hashes": hs}

def single(dom, op):
    return L.node_id(dom, [op])

# ACC recipe (overridden by --acc recipe json if given)
ACC_FILE = _arg("--acc")  # ACC recipe: under-represented primitives per domain (trainable-only ACC output).
ACC_UNDER = {
    "list": ["l_sort", "l_even", "l_dedupe", "l_rotk"],
    "arith": ["a_add11", "a_mul2"],
    "str": ["s_sortw", "s_dedup", "s_rotw", "s_revw"],
    "nlist": ["q_mod7", "q_odd", "q_sqm", "q_mulk"],
    "grid": ["g_inv", "g_fv", "g_T", "g_rot1"],
}
if ACC_FILE:
    _rec = json.load(open(ACC_FILE))
    for g in _rec.get("ranked_gaps", []):
        if g.get("under_represented_primitives"):
            ACC_UNDER[g["domain"]] = list(g["under_represented_primitives"])

def score_candidates(dom, cands, nodes, rng):
    """Generalization-first priority scoring using ONLY trainable nodes (zero held-out inspection)."""
    tr = [v for v in nodes.values() if v["domain"] == dom and not v["heldout"]]
    op_cnt = collections.Counter(op for v in tr for op in v["steps"])
    pair_cnt = collections.Counter((v["steps"][i], v["steps"][i+1]) for v in tr for i in range(len(v["steps"]) - 1))
    mid_pair_cnt = collections.Counter((v["steps"][i], v["steps"][i+1]) for v in tr if len(v["steps"]) <= 7 for i in range(len(v["steps"]) - 1))
    parent_kids = collections.Counter(p for v in tr for p in v["prereqs"])
    med_op = statistics.median([op_cnt[o] for o in L.OPS[dom]]) if L.OPS[dom] else 1.0
    med_op = max(1.0, float(med_op))

    scored = []
    for st in cands:
        if len(st) == 4 and dom == "grid":
            pairs = [(st[i], st[i+1]) for i in range(3)]
            p_score = sum(3.0 / (1.0 + pair_cnt[p]) + 2.0 / (1.0 + mid_pair_cnt[p]) for p in pairs) / 3.0
            o_score = sum(1.5 * med_op / (med_op + op_cnt[o]) for o in st) / 4.0
            k_score = 0.0
        else:
            last_pair = (st[-2], st[-1])
            p_score = 3.0 / (1.0 + pair_cnt[last_pair]) + 2.0 / (1.0 + mid_pair_cnt[last_pair])
            o_score = 1.5 * med_op / (med_op + op_cnt[st[-1]])
            pid = L.node_id(dom, st[:-1])
            k_score = 1.0 / (1.0 + parent_kids[pid])
        u = ACC_UNDER.get(dom, [])
        a_score = 0.75 * (sum(1 for o in st if o in u) / len(st))
        sc = p_score + o_score + k_score + a_score + 0.15 * rng.random()
        scored.append((sc, st))
    scored.sort(key=lambda x: -x[0])
    return [st for _, st in scored]

def main():
    os.makedirs(OUT, exist_ok=True)
    v1 = json.load(open(V1 + "/nodes.json")); man1 = json.load(open(V1 + "/manifest.json"))
    nodes = dict(v1); report = {}; FP = {}
    for n, nd in v1.items():
        FP[L.fingerprint(nd["domain"], nd["steps"])] = n
    rng = random.Random(2026122800 + int(WAVE[1:])); t_start = time.time(); levels = {}
    assert LADDER_CHAINS
    for st in LADDER_CHAINS:
        d, = [d for d, ops in L.OPS.items() if set(st) <= set(ops)]
        FP[L.fingerprint(d, list(st))] = "ladder"
    mindepth("str", 7); short("str")
    pool = ProcessPoolExecutor(JOBS)

    for dom, plan in PLAN.items():
        ops = list(L.OPS[dom])
        allowed_ops = ops if dom == "grid" else [o for o in ops if single(dom, o) in v1 and not v1[single(dom, o)]["heldout"]]
        for level, depth, want in plan:
            if dom == "grid" and level == 4:
                raw = [list(ch) for ch in itertools.product(ops, repeat=4)
                       if len(set(ch)) == 4
                       and L.pk(dom, list(ch)) != "BAD"
                       and L.node_id(dom, list(ch)) not in nodes]
                cands = score_candidates(dom, raw, nodes, rng)
            else:
                parents = [x for x in nodes.values() if x["domain"] == dom and x["level"] == level - 1 and not x["heldout"] and len(x["steps"]) == depth - 1]
                raw = []
                for p in parents:
                    for op in allowed_ops:
                        if op == p["steps"][-1]: continue
                        st = p["steps"] + [op]
                        if L.pk(dom, st) == "BAD": continue
                        if L.node_id(dom, st) in nodes or L.node_id(dom, st) in report: continue
                        raw.append(st)
                cands = score_candidates(dom, raw, nodes, rng)

            got = []; i = 0
            while len(got) < want and i < len(cands):
                batch = [c for c in cands[i:i + JOBS * 4] if L.node_id(dom, c) not in nodes and L.node_id(dom, c) not in report]
                i += JOBS * 4
                if not batch: continue
                print("   %s L%d (d=%d): %d/%d valid, %d/%d cands, %.0fs" % (dom, level, depth, len(got), want, min(i, len(cands)), len(cands), time.time() - t_start), flush=True)
                for st, r in zip(batch, pool.map(validate, [(dom, c) for c in batch])):
                    if len(got) >= want: break
                    n = L.node_id(dom, st)
                    if n in nodes or n in report: continue
                    if r["ok"] and r["fp"] in FP:
                        r = dict(r, ok=False, why="extensionally equal to " + FP[r["fp"]])
                    report[n] = {k: v for k, v in r.items() if k != "suites"}
                    if not r["ok"]: continue
                    pre = [] if (dom == "grid" and level == 4) else ([L.node_id(dom, st[:-1])] + ([] if dom == "grid" else [single(dom, st[-1])]))
                    if any(q not in nodes for q in pre):
                        report[n].update(ok=False, why="prereq missing"); continue
                    FP[r["fp"]] = n
                    nodes[n] = {"id": n, "domain": dom, "family": L.FAMILY[dom], "steps": st, "level": level, "depth": len(st),
                                "prereqs": sorted(set(pre)), "pk": L.pk(dom, st), "calib": r["calib"], "suites": r["suites"], "heldout": False}
                    got.append(n)
            k = int(round(HOLD_FRAC * len(got))); h = set(rng.sample(got, k)) if k else set()
            for n in h: nodes[n]["heldout"] = True
            levels["%s:L%d" % (dom, level)] = {"valid": len(got), "heldout": len(h), "tried": min(i, len(cands))}
            print("== %s L%d (d=%d): %d valid (%d held out), %d cands tried, %.0fs" % (dom, level, depth, len(got), len(h), min(i, len(cands)), time.time() - t_start), flush=True)

    new = [n for n in nodes if n not in v1]
    oldsteps = {(x["domain"], tuple(x["steps"])) for x in v1.values()}
    assert not set(new).intersection(v1) and not oldsteps.intersection((nodes[n]["domain"], tuple(nodes[n]["steps"])) for n in new)

    os.makedirs(OUT + "/suites", exist_ok=True)
    for n in new:
        nd = nodes[n]; pan = []; s = 0
        base = 2**54 + int(hashlib.sha1((WAVE + "panel|" + n).encode()).hexdigest()[:12], 16)
        while len(pan) < N_PANEL and s < N_PANEL * 4:
            t = L.gen(nd["domain"], nd["steps"], base + s, False); s += 1
            if t: pan.append(L.public(t))
        with gzip.open(OUT + "/suites/%s.panel.json.gz" % n.replace(":", "_"), "wt") as f:
            json.dump(pan, f)
        nd["panel"] = {"file": "suites/%s.panel.json.gz" % n.replace(":", "_"), "n": len(pan),
                       "sha": hashlib.sha1("".join(L.task_hash(t) for t in pan).encode()).hexdigest()[:16]}

    # Verify stage: check ALL existing v7 held-out panels + new v8 held-out panels
    held_hash = set()
    for n, nd in nodes.items():
        if nd["heldout"]:
            p = os.path.join(OUT if n in new else V1, nd["panel"]["file"])
            held_hash |= {L.task_hash(t) for t in json.load(gzip.open(p, "rt"))}
    ver = {}
    args = [(nodes[n]["domain"], nodes[n]["steps"], nodes[n]["suites"]["proof"]["seeds"] + nodes[n]["suites"]["shift"]["seeds"]) for n in new]
    for n, v in zip(new, pool.map(verify, args, chunksize=1)):
        ov = len(set(v["hashes"]) & held_hash)
        ver[n] = {"n": v["n"], "bad": v["bad"], "amb": v["amb"], "heldout_overlap": ov}
    fail = {n: v for n, v in ver.items() if v["n"] < N_VERIFY or v["bad"] or v["amb"] or v["heldout_overlap"]}
    print("verify: %d nodes, %d tasks, failures %d" % (len(ver), sum(v["n"] for v in ver.values()), len(fail)), flush=True)
    for n in fail:
        report[n] = dict(report.get(n, {}), ok=False, why="verify %s" % fail[n])
        nodes.pop(n)
    ch = True
    while ch:
        ch = False
        for n in [n for n in nodes if n not in v1]:
            if any(p not in nodes for p in nodes[n]["prereqs"]):
                report[n] = dict(report.get(n, {}), ok=False, why="prereq dropped")
                nodes.pop(n); ch = True

    order = sorted(nodes, key=lambda n: (nodes[n]["level"] if nodes[n]["domain"] != "grid" else nodes[n]["level"] - 3, nodes[n]["calib"]["enum_evals_median"], n))
    code = {f: hashlib.sha1(open(os.path.join(CODE_DIR, f), "rb").read()).hexdigest() for f in ("cs1lib.py", "curgen.py", "build.py", "build_ext.py")}
    code["build_next.py"] = hashlib.sha1(open(os.path.abspath(__file__), "rb").read()).hexdigest()
    man = {
        "version": WAVE,
        "base": man1["version"],
        "base_nodes_sha1": man1["nodes_sha1"],
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "quick": QUICK,
        "code_sha1": code,
        "lib": L.VERSION_LIB,
        "counts": {
            "nodes": len(nodes),
            "new": len([n for n in nodes if n not in v1]),
            "heldout": sum(v["heldout"] for v in nodes.values()),
            "trainable": sum(not v["heldout"] for v in nodes.values()),
            "by_domain_level": {k: sum(1 for w in nodes.values() if "%s:L%d" % (w["domain"], w["level"]) == k) for k in sorted({"%s:L%d" % (v["domain"], v["level"]) for v in nodes.values()})},
            "new_levels": levels,
            "rejected_new": sum(1 for r in report.values() if not r["ok"]),
            "new_trainable_by_domain": {d: sum(1 for n, w in nodes.items() if n not in v1 and w["domain"] == d and not w["heldout"]) for d in sorted({w["domain"] for w in nodes.values()})},
        },
        "verify": {"n_per_node": N_VERIFY, "nodes": len(ver), "failures": len(fail)},
        "suite_sizes": {"proof": N_PROOF, "shift": N_SHIFT, "panel": N_PANEL, "ref": N_REF},
        "order": order,
        "build_sec": round(time.time() - t_start),
    }
    json.dump(nodes, open(OUT + "/nodes.json", "w"), indent=1)
    json.dump({"new": report, "verify": ver}, open(OUT + "/report_ext.json", "w"), indent=1)
    man["nodes_sha1"] = hashlib.sha1(open(OUT + "/nodes.json", "rb").read()).hexdigest()
    json.dump(man, open(OUT + "/manifest.json", "w"), indent=1)
    print(json.dumps(man["counts"], indent=1))

if __name__ == "__main__":
    main()
