#!/usr/bin/env python3
"""wave_shard.py (GB-72): run wave_check.py on this shard's slice of WAVE_DIR/wave_new_trainable.txt, in parallel.
Same per-node temp isolation as offline-worker/run_shard.py. Read-only; never admits anything. Writes shard-<k>-summary.json."""
import json, os, shutil, subprocess, sys, time, platform
HERE = os.path.dirname(os.path.abspath(__file__))
WD = os.environ.get("WAVE_DIR", HERE)
SHARDS = max(1, int(os.environ.get("SHARDS", "1") or 1)); SHARD = int(os.environ.get("SHARD", "0") or 0)
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "results")); os.makedirs(OUT, exist_ok=True)
NODES = [l.strip() for l in open(os.path.join(WD, "wave_new_trainable.txt")) if l.strip() and not l.startswith("#")]
mine = [n for i, n in enumerate(NODES) if i % SHARDS == SHARD]
JOBS = max(1, min(len(mine), os.cpu_count() or 2))
TMPROOT = os.path.join(OUT, "node-tmp"); os.makedirs(TMPROOT, exist_ok=True)

def wrong_counts(o, found=None):
    found = [] if found is None else found
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "wrong" and isinstance(v, int): found.append(v)
            elif k == "fresh" and isinstance(v, list) and len(v) == 2 and isinstance(v[1], int): found.append(v[1])
            else: wrong_counts(v, found)
    elif isinstance(o, list):
        for v in o: wrong_counts(v, found)
    return found

print("SHARD START", SHARD, "of", SHARDS, "nodes", len(mine), "workers", JOBS, flush=True)
t0 = time.time(); running = {}; pending = list(mine); results = []
while pending or running:
    while pending and len(running) < JOBS:
        node = pending.pop(0); safe = node.replace("/", "_").replace(":", "_")
        nd = os.path.join(TMPROOT, safe); shutil.rmtree(nd, ignore_errors=True); os.makedirs(nd, exist_ok=True)
        env = dict(os.environ); env["TMPDIR"] = env["TMP"] = env["TEMP"] = nd
        env["WQ1_ML_LOCK"] = os.path.join(nd, "microloop.lock"); env["PYTHONDONTWRITEBYTECODE"] = "1"; env["WAVE_DIR"] = WD
        fo = open(os.path.join(OUT, safe + ".json"), "w"); fe = open(os.path.join(OUT, safe + ".err"), "w")
        p = subprocess.Popen(["python3", os.path.join(HERE, "wave_check.py"), node], stdout=fo, stderr=fe, env=env, cwd="/root/.sage")
        running[node] = (p, fo, fe, time.time())
    time.sleep(1)
    for node, (p, fo, fe, st) in list(running.items()):
        if p.poll() is None: continue
        fo.close(); fe.close(); del running[node]
        safe = node.replace("/", "_").replace(":", "_")
        try:
            rec = json.loads(open(os.path.join(OUT, safe + ".json")).read().strip().splitlines()[-1])
        except Exception as e:
            rec = {"node": node, "res": "no output", "error": str(e)}
        err = open(os.path.join(OUT, safe + ".err")).read()
        via = rec.get("passed_via"); passed = bool(rec.get("passed")) and via in ("ref", "b2")
        if passed and any(w != 0 for w in wrong_counts(rec.get(via) or {})):
            passed = False; via = "PASS_BUT_WRONG_NONZERO"
        results.append({"node": node, "exit": p.returncode, "passed": passed, "passed_via": via, "wall_secs": round(time.time() - st, 1), "record": rec, "stderr_tail": err[-2000:]})
        print("DONE", node, "passed", passed, "via", via, flush=True)
summary = {"shard": SHARD, "shards": SHARDS, "mode": "wave_check", "nodes_in_shard": mine, "wall_secs": round(time.time() - t0, 1),
           "runner": {"nproc": os.cpu_count(), "python": platform.python_version()},
           "passed": sum(r["passed"] for r in results), "failed": sum(not r["passed"] for r in results),
           "errors": sum(1 for r in results if r["exit"] != 0 or r["record"].get("res") == "no output"), "results": results}
json.dump(summary, open(os.path.join(OUT, "shard-%d-summary.json" % SHARD), "w"), indent=1)
print(json.dumps({k: summary[k] for k in ("shard", "wall_secs", "passed", "failed", "errors")}))
sys.exit(1 if summary["errors"] else 0)  # a crashed check fails the shard instead of silently counting as failed
