#!/usr/bin/env python3
"""Offline search for different chains for three stuck trainable puzzles.
Writes reports only. SageFree retains all live admission checks."""
import os, sys, json, time, random, hashlib, collections, signal, subprocess, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.environ.get("OUT_DIR", os.path.join(ROOT, "results"))

def dump(path, obj):
    with open(path + ".tmp", "w") as f:
        json.dump(obj, f, indent=1, default=str)
    os.replace(path + ".tmp", path)

class Limit(BaseException):
    pass

def alarm(*_):
    raise Limit("time limit")

def worker(n):
    sys.path.insert(0, os.path.join(ROOT, "offline-worker"))
    import b2_check as B
    import sp1, cb1
    CE, CUR, ML, SC = B.CE, B.CUR, B.ML, B.SC1
    cfg = json.load(open(os.path.join(HERE, "targets.json")))[n]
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
    rng = random.Random("ladder-alt-5563|" + n)
    t0 = time.time()
    safe = n.replace(":", "_")
    path = os.path.join(OUT, safe + ".json")
    excluded = {tuple(c) for c in cfg["exclude"]}
    excluded.add(tuple(spec["steps"]))
    report = {"node": n, "domain": dom, "curriculum": CUR.C["cs1"]["version"],
              "store_nodes": len(nodes), "excluded": [list(c) for c in sorted(excluded)],
              "counts": {}, "attempts": [], "passed": 0, "status": "running"}
    counts = collections.Counter()

    def save():
        report["counts"] = dict(counts)
        report["secs"] = round(time.time() - t0, 1)
        dump(path, report)

    tasks = {}
    def gen(x, count):
        if x not in tasks:
            s = trainable(x)
            nd = CUR.CS1.cur_node(s)
            rr = random.Random("ladder-screen|%s|%s" % (n, x))
            arr = []
            for i in range(count * 5):
                t, _, _ = CUR.CS1.gen_node(CUR.C, nd, rr.getrandbits(40), None)
                if t is not None:
                    arr.append(t)
                if len(arr) >= count:
                    break
            tasks[x] = arr
        return tasks[x]

    own = gen(n, 6)
    if len(own) < 6:
        raise RuntimeError("could not generate training tasks")
    rivals = list(cfg["rivals"])
    for r in rivals:
        gen(r, 12)

    def params(ch):
        kinds = {CE.PKIND.get(o) for o in ch} - {None}
        if len(kinds) > 1:
            return None
        return CE.pvals(kinds.pop() if kinds else None)

    def run(ch, x, p):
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

    def solve(ch, t):
        ps = params(ch)
        out = []
        for p in ps:
            if all(run(ch, a, p) == b for a, b in t["train"]):
                r = run(ch, t["test_in"], p)
                if r is not None and r not in out:
                    out.append(r)
        return out[0] if len(out) == 1 else None

    def correct(ch, ts, minimum):
        good = 0
        for i, t in enumerate(ts):
            a = solve(ch, t)
            if a is not None:
                a = sp1.norm(a, fam)
            if a is None:
                if len(ts) - (i + 1) + good < minimum:
                    return False
            elif a == t["answer"]:
                good += 1
            else:
                return False
        return good >= minimum

    def rival_ok(ch, rs):
        for r in rs:
            for t in gen(r, 12):
                ok = True
                for q in cb1.probes(t):
                    a = solve(ch, q)
                    a = sp1.norm(a, fam) if a is not None else None
                    if a is None or not ML.score(q, a)[0]:
                        ok = False
                        break
                if ok:
                    a = solve(ch, t)
                    a = sp1.norm(a, fam) if a is not None else None
                    if a is not None and not ML.score(t, a)[0]:
                        return False
        return True

    def valid(ch):
        return 1 <= len(ch) <= 11 and params(ch) is not None

    def mutate(ch):
        ch = list(ch)
        if not ch:
            return ()
        m = rng.random()
        i = rng.randrange(len(ch))
        if m < .16:
            del ch[i]
        elif m < .36 and len(ch) > 1:
            j = min(i + 1, len(ch) - 1) if i + 1 < len(ch) else i - 1
            ch[i], ch[j] = ch[j], ch[i]
        elif m < .59:
            ch.insert(rng.randrange(len(ch) + 1), rng.choice(ops))
        elif m < .77:
            ch[i] = rng.choice(ops)
        elif m < .91:
            j = rng.randrange(len(ch) + 1)
            seg = [rng.choice(ops), rng.choice(ops)]
            ch[j:j] = seg
        else:
            start = rng.randrange(len(ch))
            length = rng.randint(2, 3)
            ch[start:start + length] = [rng.choice(ops) for _ in range(rng.randint(1, 2))]
        return tuple(ch)

    seen = set(excluded)
    good_pool = list(sorted(excluded))

    def candidates():
        # All single-edit neighbours first, shorter ones included.
        for base in sorted(excluded):
            for i in range(len(base)):
                yield base[:i] + base[i+1:]
            for i in range(len(base)):
                for j in range(i + 1, len(base)):
                    c = list(base); c[i], c[j] = c[j], c[i]
                    yield tuple(c)
            for i in range(len(base) + 1):
                for o in ops:
                    yield base[:i] + (o,) + base[i:]
            for i in range(len(base)):
                for o in ops:
                    yield base[:i] + (o,) + base[i+1:]
        # Short independent chains.
        front = [()]
        for depth in range(2):
            nxt = []
            for c in front:
                for o in ops:
                    d = c + (o,)
                    if valid(d):
                        nxt.append(d)
                        yield d
            front = nxt
        while True:
            c = tuple(rng.choice(good_pool))
            k = rng.choice([1, 1, 2, 2, 2, 3, 3, 4, 5])
            for _ in range(k):
                c = mutate(c)
            yield c

    it = candidates()
    behaviors = collections.Counter()
    probes = CE._probes(dom, 4)

    def signature(ch):
        ps = params(ch)
        vals = []
        for p in ps:
            vals.append([run(ch, x, p) for x in probes])
        return hashlib.sha1(json.dumps([ps, vals], default=str).encode()).hexdigest()

    signal.signal(signal.SIGALRM, alarm)
    save()
    try:
        while time.time() - t0 < 30 * 60 and report["passed"] < 1:
            counts["generated"] += 1
            if counts["generated"] % 50000 == 0:
                save()
                print(n, dict(counts), round(time.time() - t0), flush=True)
            c = tuple(next(it))
            if c in seen or not valid(c):
                continue
            seen.add(c)
            if len(seen) > 500000:
                break
            counts["distinct"] += 1
            if not correct(c, own[:2], 2):
                continue
            if not correct(c, own, 6):
                continue
            counts["solves_screen"] += 1
            if len(good_pool) < 300:
                good_pool.append(c)
            else:
                good_pool[rng.randrange(len(excluded), len(good_pool))] = c
            if not rival_ok(c, rivals):
                counts["known_false_fit"] += 1
                continue
            sig = signature(c)
            behaviors[sig] += 1
            if behaviors[sig] > 2:
                counts["duplicate_behavior"] += 1
                continue
            counts["screen_passed"] += 1
            src = CE.program_src(dom, list(c))
            a = {"chain": list(c)}
            report["attempts"].append(a)
            save()
            started = time.time()
            remaining = int(75 * 60 - (time.time() - t0))
            signal.alarm(max(1, min(20 * 60, remaining)))
            try:
                # Run cross-check first to reject false fits early; passing requires every gate.
                x = SC.xcheck(B.W, src, n)
                a["xcheck"] = B.xsum(x)
                a["xcheck_detail"] = x.get("why")
                if not x.get("ok"):
                    a["res"] = "cross-type false fit"
                    for r in B.parse_rivals(x):
                        if r not in rivals and r in nodes and not nodes[r].get("heldout") and r not in hold:
                            gen(r, 12)
                            rivals.append(r)
                else:
                    result = B.four(n, src)
                    a["full"] = B.clean(result)
                    a["res"] = result.get("res")
                    if a["res"] != "PASS":
                        for r in B.parse_rivals(result.get("_x") or {}):
                            if r not in rivals and r in nodes and not nodes[r].get("heldout") and r not in hold:
                                gen(r, 12)
                                rivals.append(r)
                    if a["res"] == "PASS":
                        # Verify prefix rungs against the prefixes' own transformations.
                        rungs = []
                        full_base = tuple(spec["steps"])
                        for length in range(1, len(c) + 1):
                            ch = c[:length]
                            src_r = CE.program_src(dom, list(ch))
                            env = {}
                            exec(src_r, env)
                            correct_n = wrong_n = 0
                            rr = random.Random("rung|%s|%d" % (n, length))
                            L = CUR.CS1.lib(CUR.C)
                            for _ in range(1000):
                                t = L.gen(dom, list(ch), rr.getrandbits(40), False)
                                if not t:
                                    continue
                                t = {k: v for k, v in t.items() if not k.startswith("_") and k != "shifted"}
                                ans = env["solve"](sp1.view(t))
                                if ans is not None:
                                    ans = sp1.norm(ans, fam)
                                if ans is not None:
                                    if ans == t["answer"]:
                                        correct_n += 1
                                    else:
                                        wrong_n += 1
                                if correct_n + wrong_n >= 250:
                                    break
                            rungs.append({"chain": list(ch), "answered": correct_n + wrong_n,
                                          "correct": correct_n, "wrong": wrong_n,
                                          "verified": correct_n >= 200 and wrong_n == 0})
                        a["rungs"] = rungs
                        final = a["full"]
                        clean = (final.get("fresh", [0, 1])[1] == 0 and
                                 (final.get("xcheck") or {}).get("wrong") == 0)
                        if clean and all(r["wrong"] == 0 for r in rungs):
                            report["passed"] += 1
                            a["ready_for_review"] = True
                            a["all_rungs_verified"] = all(r["verified"] for r in rungs)
                        else:
                            a["res"] = "rung or final check failed"
            except Limit as e:
                a["res"] = "timeout: " + str(e)
            except Exception as e:
                a["res"] = "error"
                a["error"] = repr(e)
                a["trace"] = traceback.format_exc()[-2000:]
            finally:
                signal.alarm(0)
            a["secs"] = round(time.time() - started, 1)
            save()
            print(n, a["chain"], a.get("res"), flush=True)
            if len(report["attempts"]) >= 12:
                break
            if sum(1 for z in report["attempts"] if z.get("res") == "error") >= 3:
                break
        report["status"] = "done"
    finally:
        if report["status"] == "running":
            report["status"] = "interrupted"
        save()

def main():
    os.makedirs(OUT, exist_ok=True)
    if len(sys.argv) > 1:
        worker(sys.argv[1])
        return
    targets = json.load(open(os.path.join(HERE, "targets.json")))
    procs = []
    for n in targets:
        safe = n.replace(":", "_")
        td = os.path.join("/tmp", "ladder-" + safe)
        os.makedirs(td, exist_ok=True)
        env = dict(os.environ, TMPDIR=td, TEMP=td, TMP=td,
                   WQ1_ML_LOCK=os.path.join(td, "microloop.lock"),
                   PYTHONDONTWRITEBYTECODE="1", OUT_DIR=OUT)
        log = open(os.path.join(OUT, safe + ".log"), "w")
        p = subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), n],
                             env=env, stdout=log, stderr=subprocess.STDOUT, cwd="/root/.sage")
        procs.append((n, p, log))
    failed = 0
    deadline = time.time() + 78 * 60
    for n, p, log in procs:
        try:
            rc = p.wait(timeout=max(1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            rc = p.wait()
        log.close()
        text = open(os.path.join(OUT, n.replace(":", "_") + ".log")).read()
        print("=====", n, "exit", rc)
        print(text[-12000:], flush=True)
        failed += int(rc != 0)
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
