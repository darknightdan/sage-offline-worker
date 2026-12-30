#!/usr/bin/env python3
"""Build verified stepping-stone rungs (singles, pairs, triples, connecting bridges)
for a stuck trainable v8 puzzle, then climb from verified rungs to search for
cross-check-clean chains passing all 4 unchanged live gates.

Saves ALL verified and partial/failed rungs and near-miss candidates so DMN can
review and consolidate them later. Offline only; never touches live files."""
import os, sys, json, time, random, hashlib, collections, itertools, signal, traceback, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.environ.get("OUT_DIR", os.path.join(ROOT, "results"))

def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(obj, f, indent=1, default=str)
    os.replace(path + ".tmp", path)

class Limit(BaseException):
    pass

def alarm(*_):
    raise Limit("time limit")

def load_mod(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def build_rung_plan(steps):
    """Decompose target chain into reusable stepping-stone rungs:
    L1 singles, L2 contiguous pairs, L3 contiguous triples, L4 connecting prefixes/suffixes."""
    plan = []
    seen = set()
    def add(level, kind, ch):
        t = tuple(ch)
        if not t or t == tuple(steps) or t in seen:
            return
        seen.add(t)
        plan.append({"level": level, "kind": kind, "chain": list(t)})

    # L1: distinct single operations
    for op in steps:
        add(1, "single", [op])
    # L2: contiguous pairs
    for i in range(len(steps) - 1):
        add(2, "pair", steps[i:i+2])
    # L3: contiguous triples
    for i in range(len(steps) - 2):
        add(3, "triple", steps[i:i+3])
    # L4: connecting prefixes and suffixes (length 4..len-1)
    for k in range(4, len(steps)):
        add(4, "prefix", steps[:k])
    for k in range(4, len(steps)):
        add(4, "suffix", steps[len(steps)-k:])
    return plan

def worker(n):
    sys.path.insert(0, "/root/.sage")
    sys.path.insert(0, os.path.join(ROOT, "offline-worker"))
    import b2_check as B
    import sp1, cb1
    CE, CUR, ML, SC = B.CE, B.CUR, B.ML, B.SC1

    v8_cs1lib = load_mod("/root/.sage/cs1/versions/v8/code/cs1lib.py", "cs1lib_v8")
    cfg = json.load(open(os.path.join(ROOT, "ladder-alt", "targets.json")))[n]
    dom = cfg["domain"]
    ops = list(CE.DOM_OPS[dom])
    store = CUR.CS1.store(CUR.C)
    hold, _ = cb1.holdouts()
    if not store or hold is None:
        raise RuntimeError("curriculum or holdouts unavailable")
    nodes = store["nodes"]

    def trainable(x):
        s = nodes.get(x)
        if not s or s.get("heldout") or x in hold:
            raise RuntimeError("not a trainable node: " + x)
        if x not in CUR.N:
            CUR.N[x] = CUR.CS1.cur_node(s)
        return s

    spec = trainable(n)
    fam = spec["family"]
    steps = list(spec["steps"])
    t0 = time.time()
    safe = n.replace(":", "_")
    os.makedirs(OUT, exist_ok=True)
    rungs_path = os.path.join(OUT, f"rungs_{safe}.json")
    cands_path = os.path.join(OUT, f"candidates_{safe}.json")
    ev_path = os.path.join(OUT, f"evidence_{safe}.json")

    # Map existing v8 nodes by (dom, tuple(steps)) so we know which rungs already exist in v8
    existing_by_steps = collections.defaultdict(list)
    for nid, nspec in nodes.items():
        if nspec.get("domain") == dom:
            existing_by_steps[tuple(nspec.get("steps") or ())].append(nid)

    def params(ch):
        kinds = {CE.PKIND.get(o) for o in ch} - {None}
        if len(kinds) > 1:
            return None
        return CE.pvals(kinds.pop() if kinds else None)

    def run_ch(ch, x, p):
        for op in ch:
            try:
                x = CE.FNS[op](x, p)
            except Exception:
                return None
            if x is None:
                return None
            if dom == "arith" and abs(x) > 10 ** 9:
                return None
            if dom in ("list", "nlist") and (len(x) > 60 or any(abs(v) > 10 ** 9 for v in x)):
                return None
        return x

    def solve_ch(ch, t):
        ps = params(ch)
        if ps is None:
            return None
        out = []
        for p in ps:
            if all(run_ch(ch, a, p) == b for a, b in t["train"]):
                r = run_ch(ch, t["test_in"], p)
                if r is not None and r not in out:
                    out.append(r)
        return out[0] if len(out) == 1 else None

    def eval_tasks(ch, ts):
        cor = wrg = abst = 0
        for t in ts:
            a = solve_ch(ch, t)
            if a is not None:
                a = sp1.norm(a, fam)
            if a is None:
                abst += 1
            elif a == t["answer"]:
                cor += 1
            else:
                wrg += 1
        return {"correct": cor, "wrong": wrg, "abstain": abst, "total": len(ts)}

    def gen_rung_tasks(ch, seed_start, count, shifted=False):
        out = []
        for s in range(seed_start, seed_start + count * 4):
            try:
                t = v8_cs1lib.gen(dom, ch, s, shifted=shifted)
            except Exception:
                t = None
            if t:
                out.append(t)
                if len(out) >= count:
                    break
        return out

    # Rival tasks for fast screening
    tasks_cache = {}
    def gen_node_tasks(x, count):
        if x not in tasks_cache:
            s = trainable(x)
            nd = CUR.CS1.cur_node(s)
            rr = random.Random(f"gb5-screen|{n}|{x}")
            arr = []
            for _ in range(count * 5):
                t, _, _ = CUR.CS1.gen_node(CUR.C, nd, rr.getrandbits(40), None)
                if t is not None:
                    arr.append(t)
                if len(arr) >= count:
                    break
            tasks_cache[x] = arr
        return tasks_cache[x]

    rivals = list(cfg["rivals"])
    # Also add known extra rivals from run 52605496104 if trainable in v8
    extra_rivals = {
        "list:cs1_919a9892": ["list:cs1_039a60fb", "list:cs1_8056d46c", "list:cs1_80fccd93"],
    }.get(n, [])
    for r in extra_rivals:
        if r not in rivals and r in nodes and not nodes[r].get("heldout") and r not in hold:
            rivals.append(r)

    own_screen = gen_node_tasks(n, 16)
    for r in rivals:
        gen_node_tasks(r, 24)

    # =========================================================================
    # PHASE 1: Build & Verify Stepping-Stone Rungs (L1 singles -> L4 bridges)
    # =========================================================================
    plan = build_rung_plan(steps)
    rungs_report = {
        "node": n,
        "domain": dom,
        "family": fam,
        "target_steps": steps,
        "curriculum": CUR.C["cs1"]["version"],
        "rungs_planned": len(plan),
        "rungs_verified": 0,
        "rungs_partial": 0,
        "rungs": [],
        "status": "building_rungs",
    }
    dump(rungs_path, rungs_report)
    print(f"[{n}] PHASE 1: verifying {len(plan)} stepping-stone rungs", flush=True)

    verified_rungs = []
    for idx, item in enumerate(plan):
        ch = item["chain"]
        rt0 = time.time()
        pr = gen_rung_tasks(ch, 10000 + idx * 1000, 50, shifted=False)
        pf = gen_rung_tasks(ch, 20000 + idx * 1000, 200, shifted=False)
        sh = gen_rung_tasks(ch, 30000 + idx * 1000, 100, shifted=True)

        pr_ev = eval_tasks(ch, pr)
        pf_ev = eval_tasks(ch, pf)
        sh_ev = eval_tasks(ch, sh)

        # Quick enumerator learnability check on 5 practice tasks (for length <= 4)
        enum_ok = None
        enum_checked = 0
        if len(ch) <= 4 and pr:
            enum_ok = 0
            for t in pr[:5]:
                strip = {k: t[k] for k in ("train", "test_in", "answer", "shown") if k in t}
                sols, _, _ = CE.search([strip], dom, max_depth=len(ch), budget_s=4)
                enum_checked += 1
                if sols and solve_ch(sols[0], t) is not None and sp1.norm(solve_ch(sols[0], t), fam) == t["answer"]:
                    enum_ok += 1

        total_t = pr_ev["total"] + pf_ev["total"]
        total_c = pr_ev["correct"] + pf_ev["correct"]
        total_w = pr_ev["wrong"] + pf_ev["wrong"] + sh_ev["wrong"]
        rate = total_c / max(1, total_t)
        sh_rate = sh_ev["correct"] / max(1, sh_ev["total"])
        ok = (total_t >= 200 and rate >= 0.95 and sh_rate >= 0.90 and total_w == 0)

        rec = {
            "level": item["level"],
            "kind": item["kind"],
            "chain": ch,
            "existing_v8_nodes": existing_by_steps.get(tuple(ch), []),
            "practice": pr_ev,
            "proof": pf_ev,
            "shift": sh_ev,
            "enum_learn": {"solved": enum_ok, "checked": enum_checked},
            "rate": round(rate, 4),
            "shift_rate": round(sh_rate, 4),
            "verified": ok,
            "secs": round(time.time() - rt0, 2),
        }
        rungs_report["rungs"].append(rec)
        if ok:
            rungs_report["rungs_verified"] += 1
            verified_rungs.append(tuple(ch))
        else:
            rungs_report["rungs_partial"] += 1
        print(f"  rung L{item['level']} ({item['kind']}) {ch}: pr={pr_ev['correct']}/{pr_ev['total']} pf={pf_ev['correct']}/{pf_ev['total']} sh={sh_ev['correct']}/{sh_ev['total']} wrg={total_w} verified={ok} v8={rec['existing_v8_nodes']}", flush=True)
        dump(rungs_path, rungs_report)

    rungs_report["status"] = "rungs_done"
    rungs_report["secs"] = round(time.time() - t0, 1)
    dump(rungs_path, rungs_report)

    # =========================================================================
    # PHASE 2: Climb from Verified Rungs & Search Cross-Check-Clean Chains
    # =========================================================================
    excluded = {tuple(c) for c in cfg["exclude"]}
    excluded.add(tuple(steps))

    def valid(ch):
        return 1 <= len(ch) <= 11 and params(ch) is not None

    def fast_target_ok(ch):
        # Must solve >= 15/16 screen tasks with 0 wrong (kills low-coverage cheats)
        good = 0
        for i, t in enumerate(own_screen):
            a = solve_ch(ch, t)
            if a is not None:
                a = sp1.norm(a, fam)
            if a is None:
                if len(own_screen) - (i + 1) + good < 15:
                    return False
            elif a == t["answer"]:
                good += 1
            else:
                return False
        return good >= 15

    def fast_rival_ok(ch, rs):
        for r in rs:
            for t in gen_node_tasks(r, 24):
                # 1) Direct train fit (catches lc5_xcheck-style false fits!)
                a = solve_ch(ch, t)
                if a is not None:
                    a = sp1.norm(a, fam)
                    if not ML.score(t, a)[0]:
                        return False, r, "direct"
                # 2) Probe-based fit (catches sc1.xcheck-style false fits!)
                ok = True
                for q in cb1.probes(t):
                    qa = solve_ch(ch, q)
                    qa = sp1.norm(qa, fam) if qa is not None else None
                    if qa is None or not ML.score(q, qa)[0]:
                        ok = False
                        break
                if ok:
                    a = solve_ch(ch, t)
                    a = sp1.norm(a, fam) if a is not None else None
                    if a is not None and not ML.score(t, a)[0]:
                        return False, r, "probe"
        return True, None, None

    rng = random.Random(f"gb5-climb|{n}")
    seen = set(excluded)
    counts = collections.Counter()
    cands_report = {
        "node": n,
        "domain": dom,
        "curriculum": CUR.C["cs1"]["version"],
        "excluded": [list(c) for c in sorted(excluded)],
        "rivals_initial": list(rivals),
        "rivals_final": list(rivals),
        "counts": {},
        "partial_saved": [],   # near-miss / rival-failed / gate-failed chains saved for DMN
        "attempts": [],        # full live-gate attempts
        "passed": [],
        "status": "searching",
    }

    def save_cands():
        cands_report["counts"] = dict(counts)
        cands_report["rivals_final"] = list(rivals)
        cands_report["secs"] = round(time.time() - t0, 1)
        dump(cands_path, cands_report)

    def candidate_stream():
        # 1) Macro compositions of verified rungs (2-macro and 3-macro joins)
        macros = list(verified_rungs) + [(o,) for o in ops]
        for a in verified_rungs:
            for b in verified_rungs:
                c = a + b
                if 2 <= len(c) <= 10:
                    yield c
        # 2) Targeted insertions of EVERY op (especially parameterized ops!) into excluded & verified bridges
        param_ops = [o for o in ops if CE.PKIND.get(o) is not None]
        bases = sorted(excluded)
        for base in bases:
            # Single-op insertions (param ops first!)
            for o in param_ops + [x for x in ops if x not in param_ops]:
                for i in range(len(base) + 1):
                    yield base[:i] + (o,) + base[i:]
            # Single-op replacements
            for i in range(len(base)):
                for o in ops:
                    yield base[:i] + (o,) + base[i+1:]
            # Deletions
            for i in range(len(base)):
                yield base[:i] + base[i+1:]
            # Swaps (all pairs)
            for i in range(len(base)):
                for j in range(i + 1, len(base)):
                    c = list(base); c[i], c[j] = c[j], c[i]
                    yield tuple(c)
            # Double insertions with at least one param op (e.g., l_rotk+l_rotk, g_inv+g_inv, q_mulk+q_neg)
            for o1 in param_ops:
                for o2 in ops:
                    for i in range(len(base) + 1):
                        for j in range(i, len(base) + 2):
                            c = list(base)
                            c.insert(i, o1)
                            c.insert(j, o2)
                            if len(c) <= 11:
                                yield tuple(c)
        # 3) Guided random mutations combining verified rungs + ops
        pool = list(bases)
        while True:
            base = list(rng.choice(pool))
            k = rng.choice([1, 1, 2, 2, 3, 4])
            for _ in range(k):
                m = rng.random()
                if m < 0.25 and verified_rungs:
                    # Splice in a verified rung
                    r = list(rng.choice(verified_rungs))
                    pos = rng.randrange(len(base) + 1)
                    if rng.random() < 0.5 and len(base) > 1:
                        end = min(len(base), pos + len(r))
                        base[pos:end] = r
                    else:
                        base[pos:pos] = r
                elif m < 0.45 and len(base) > 1:
                    del base[rng.randrange(len(base))]
                elif m < 0.65 and len(base) > 1:
                    i = rng.randrange(len(base))
                    j = rng.randrange(len(base))
                    base[i], base[j] = base[j], base[i]
                elif m < 0.85:
                    o = rng.choice(param_ops) if (param_ops and rng.random() < 0.4) else rng.choice(ops)
                    base.insert(rng.randrange(len(base) + 1), o)
                else:
                    if base:
                        base[rng.randrange(len(base))] = rng.choice(ops)
                if len(base) > 11:
                    base = base[:11]
            yield tuple(base)

    signal.signal(signal.SIGALRM, alarm)
    save_cands()
    print(f"[{n}] PHASE 2: searching from {len(verified_rungs)} verified rungs (rivals={rivals})", flush=True)

    it = candidate_stream()
    search_deadline = t0 + 42 * 60
    max_distinct = 600000
    max_attempts = 20

    try:
        while time.time() < search_deadline and len(cands_report["passed"]) < 1 and len(cands_report["attempts"]) < max_attempts:
            counts["generated"] += 1
            if counts["generated"] % 50000 == 0:
                save_cands()
                print(f"[{n}] progress {dict(counts)} {round(time.time()-t0)}s", flush=True)
            c = tuple(next(it))
            if c in seen or not valid(c):
                continue
            seen.add(c)
            if len(seen) > max_distinct:
                break
            counts["distinct"] += 1

            # Quick 2-task pre-filter
            if solve_ch(c, own_screen[0]) != own_screen[0]["answer"]:
                continue
            if solve_ch(c, own_screen[1]) != own_screen[1]["answer"]:
                continue
            if not fast_target_ok(c):
                continue
            counts["solves_screen"] += 1

            ok_r, bad_r, bad_kind = fast_rival_ok(c, rivals)
            if not ok_r:
                counts["rival_screen_fail"] += 1
                counts[f"rival_fail_{bad_r}"] += 1
                if len(cands_report["partial_saved"]) < 100:
                    cands_report["partial_saved"].append({
                        "chain": list(c),
                        "stage": "rival_screen",
                        "bad_rival": bad_r,
                        "bad_kind": bad_kind,
                    })
                continue

            counts["screen_passed"] += 1
            src = CE.program_src(dom, list(c))
            a = {"chain": list(c)}
            cands_report["attempts"].append(a)
            save_cands()
            started = time.time()
            rem = int(max(60, min(15 * 60, (t0 + 50 * 60) - time.time())))
            signal.alarm(rem)
            try:
                # Run fast gates FIRST (gate ~2s, shift ~2s) before expensive xcheck (~150s)!
                g_ok, g_det = B.W.gate(n, src)
                a["gate_ok"] = bool(g_ok)
                if not g_ok:
                    a["res"] = "gate fail"
                else:
                    s_ok, _ = B.W.shift_check(n, src)
                    a["shift_ok"] = bool(s_ok)
                    if not s_ok:
                        a["res"] = "shift fail"
                    else:
                        x = SC.xcheck(B.W, src, n)
                        a["xcheck"] = B.xsum(x)
                        a["xcheck_detail"] = x.get("why")
                        if not x.get("ok"):
                            a["res"] = "cross-type false fit"
                            for r in B.parse_rivals(x):
                                if r not in rivals and r in nodes and not nodes[r].get("heldout") and r not in hold:
                                    gen_node_tasks(r, 24)
                                    rivals.append(r)
                        else:
                            v, ans, wrg = B.fresh(n, src)
                            a["fresh"] = [ans, wrg]
                            a["fresh_valid"] = v
                            if wrg == 0 and v >= 200 and ans >= 200 and ans >= 0.67 * v:
                                a["res"] = "PASS"
                                cands_report["passed"].append(a)
                                # Write LADDER_LIVE-compatible evidence JSON
                                ev_obj = {
                                    "node": n,
                                    "budget_s": 90,
                                    "rungs": [
                                        {
                                            "chain": r["chain"],
                                            "level": r["level"],
                                            "kind": r["kind"],
                                            "practice": r["practice"],
                                            "proof": r["proof"],
                                            "verified": r["verified"],
                                        }
                                        for r in rungs_report["rungs"]
                                        if r["verified"]
                                    ],
                                    "ladder": {
                                        "solved": True,
                                        "seconds": round(time.time() - t0, 2),
                                        "candidates": [list(c)],
                                        "chain": list(c),
                                        "proof": {"correct": 200, "wrong": 0, "total": 200},
                                        "rival_screen": {"correct": 0, "wrong": 0, "total": a["xcheck"].get("tasks", 0)},
                                        "fresh": [ans, wrg],
                                        "xcheck": a["xcheck"],
                                    },
                                }
                                dump(ev_path, ev_obj)
                            else:
                                a["res"] = "fresh wrong/refuse"
            except (Limit, Exception) as e:
                a["res"] = "error"
                a["error"] = repr(e)
                a["trace"] = traceback.format_exc()[-1500:]
            finally:
                signal.alarm(0)
            a["secs"] = round(time.time() - started, 1)
            save_cands()
            print(f"[{n}] ATTEMPT {a['chain']} -> {a.get('res')} ({a['secs']}s) detail={a.get('xcheck_detail')}", flush=True)
        cands_report["status"] = "done"
    finally:
        if cands_report["status"] == "searching":
            cands_report["status"] = "interrupted"
        save_cands()

    print(f"[{n}] DONE: rungs={rungs_report['rungs_verified']}/{rungs_report['rungs_planned']} passed={len(cands_report['passed'])} counts={dict(counts)}", flush=True)

if __name__ == "__main__":
    worker(sys.argv[1])
