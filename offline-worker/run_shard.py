#!/usr/bin/env python3
"""Offline Sage ladder check shard runner for GitHub Actions.

Runs bench_node.py (read-only replay of the ladder_live 4-gate check, plus the
exp5445 B1 guard for grids) for this shard's slice of the node list, in parallel
across the runner's CPU cores. Never admits anything: it only writes JSON reports.
"""
import argparse, json, os, shutil, subprocess, sys, time, platform

HERE_EARLY = os.path.dirname(os.path.abspath(__file__))
_RAW_NODES = os.environ.get("NODES", "").strip()
if _RAW_NODES == "ALL_V8_NEW_TRAINABLE":
    NODES = [ln.strip() for ln in open(os.path.join(HERE_EARLY, "v8_new_trainable.txt")) if ln.strip() and not ln.startswith("#")]
elif _RAW_NODES == "ALL_V7_NEW_TRAINABLE":
    NODES = [ln.strip() for ln in open(os.path.join(HERE_EARLY, "v7_new_trainable.txt")) if ln.strip() and not ln.startswith("#")]
elif _RAW_NODES == "ALL_V6_NEW_TRAINABLE":
    NODES = [ln.strip() for ln in open(os.path.join(HERE_EARLY, "v6_new_trainable.txt")) if ln.strip() and not ln.startswith("#")]
elif _RAW_NODES == "ALL_REMAINING_V5":
    NODES = [ln.strip() for ln in open(os.path.join(HERE_EARLY, "remaining_v5_nodes.txt")) if ln.strip() and not ln.startswith("#")]
elif _RAW_NODES == "ALL_UNUSED_V5":
    # Full list of unused v5 curriculum nodes, committed in the repo so the
    # workflow_dispatch input stays short.
    NODES = [ln.strip() for ln in open(os.path.join(HERE_EARLY, "unused_v5_nodes.txt")) if ln.strip() and not ln.startswith("#")]
else:
    NODES = [n.strip() for n in _RAW_NODES.replace(chr(10), ",").split(",") if n.strip()]
MODE = os.environ.get("MODE", "b1_check").strip() or "b1_check"
SHARDS = max(1, int(os.environ.get("SHARDS", "1") or 1))
SHARD = int(os.environ.get("SHARD", "0") or 0)

# Parallel packing: run up to min(len(shard nodes), workers) nodes at once.
# workers = --workers N, else SAGE_WORKERS, else JOBS (legacy), else os.cpu_count() (or 2).
ap = argparse.ArgumentParser(description="Offline Sage shard runner")
ap.add_argument("--workers", type=int, default=None, help="max nodes to run in parallel in this shard")
ARGS, _unknown = ap.parse_known_args()
def _int_env(name):
    try:
        v = int(os.environ.get(name, "") or 0)
        return v if v > 0 else None
    except ValueError:
        return None
REQ_WORKERS = (ARGS.workers if ARGS.workers and ARGS.workers > 0 else None) or _int_env("SAGE_WORKERS") or _int_env("JOBS") or (os.cpu_count() or 2)
ROOT = os.environ.get("SNAPSHOT_ROOT", "/root")
HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "bench_node.py")
UNUSED = os.path.join(HERE, "inject_check.py")
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "results"))

if MODE not in ("bench", "b1_check", "ladder_check", "unused_check", "v5_check", "chain_check", "b2_check", "v6_check", "v7_check", "v8_check"):
    sys.exit("unknown mode: %s" % MODE)
GUARD = MODE in ("bench", "b1_check")

mine = [n for i, n in enumerate(NODES) if i % SHARDS == SHARD]
JOBS = max(1, min(len(mine), REQ_WORKERS)) if mine else 1
os.makedirs(OUT, exist_ok=True)
TMPROOT = os.path.join(OUT, "node-tmp")
os.makedirs(TMPROOT, exist_ok=True)


def specs():
    info = {"cpu_count": os.cpu_count(), "python": platform.python_version(), "platform": platform.platform()}
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal:"):
                info["mem_total_mb"] = int(line.split()[1]) // 1024
    except Exception:
        pass
    try:
        info["nproc"] = int(subprocess.check_output(["nproc"], text=True).strip())
    except Exception:
        pass
    try:
        info["cpu_model"] = [l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")][0]
    except Exception:
        pass
    return info


# Default: snapshot is bind-mounted at /root by the workflow, run the check directly.
# SAGE_OUTER_BWRAP=1: old behaviour, wrap in an outer bwrap that binds ROOT over /root
# (only where nested unprivileged user namespaces are allowed).
OUTER_BWRAP = os.environ.get("SAGE_OUTER_BWRAP", "0") == "1"

def cmd_for(node):
    CHAIN = os.path.join(HERE, "chain_check.py")
    B2 = os.path.join(HERE, "b2_check.py")
    V6 = os.path.join(HERE, "v6_check.py")
    V7 = os.path.join(HERE, "v7_check.py")
    V8 = os.path.join(HERE, "v8_check.py")
    inner = ["python3", V8, node] if MODE == "v8_check" else (["python3", V7, node] if MODE == "v7_check" else (["python3", V6, node] if MODE == "v6_check" else (["python3", B2, node] if MODE == "b2_check" else (["python3", CHAIN, node] if MODE == "chain_check" else (["python3", UNUSED, node] if MODE in ("unused_check", "v5_check") else ["python3", BENCH, node] + (["--guard"] if GUARD else []))))))
    if not OUTER_BWRAP:
        return inner
    # bind the snapshot root over /root (same as the local bench); avoids needing a writable /root/.sage mountpoint
    return ["bwrap", "--bind", "/", "/", "--bind", ROOT, "/root",
            "--dev", "/dev", "--proc", "/proc", "--chdir", "/root/.sage"] + inner


def wrong_counts(rec):
    """Collect every 'wrong' count in the record."""
    found = []
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "wrong" and isinstance(v, int):
                    found.append(v)
                elif k == "fresh" and isinstance(v, list) and len(v) == 2 and isinstance(v[1], int):
                    found.append(v[1])
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(rec)
    return found


def verdict(rec):
    if MODE in ("unused_check", "v5_check"):
        vias = rec.get("passed_via") or []
        if rec.get("passed") and vias:
            for k in vias:
                if any(w != 0 for w in wrong_counts(rec.get(k) or {})):
                    return False, "PASS_BUT_WRONG_NONZERO"
            return True, "+".join(vias)
        return False, None
    if MODE in ("b2_check", "v6_check", "v7_check", "v8_check"):
        via = rec.get("passed_via")
        if rec.get("passed") and via in ("ref", "b2"):
            if any(w != 0 for w in wrong_counts(rec.get(via) or {})):
                return False, "PASS_BUT_WRONG_NONZERO"
            return True, via
        return False, None
    if MODE == "chain_check":
        if rec.get("passed") and rec.get("res") == "PASS":
            if any(w != 0 for w in wrong_counts(rec)):
                return False, "PASS_BUT_WRONG_NONZERO"
            return True, "chain"
        return False, None
    raw = rec.get("raw") or {}
    b1 = rec.get("b1") or {}
    raw_pass = raw.get("res") == "PASS"
    b1_pass = b1.get("res") == "PASS"
    if MODE == "ladder_check":
        passed = raw_pass
    else:
        passed = raw_pass or b1_pass
    # zero-wrong: a PASS is only accepted if every wrong count on the passing path is 0
    if passed:
        path = raw if raw_pass else b1
        if any(w != 0 for w in wrong_counts(path)):
            return False, "PASS_BUT_WRONG_NONZERO"
    return passed, ("raw" if raw_pass else ("b1" if b1_pass else None))


SPECS = specs()
print("SHARD START shard", SHARD, "of", SHARDS, "nodes_in_shard", len(mine), "workers", JOBS,
      "requested_workers", REQ_WORKERS, "nproc", SPECS.get("nproc"), "cpu_count", SPECS.get("cpu_count"),
      "mem_total_mb", SPECS.get("mem_total_mb"), flush=True)
t0 = time.time()
running = {}
pending = list(mine)
results = []
while pending or running:
    while pending and len(running) < JOBS:
        node = pending.pop(0)
        safe = node.replace("/", "_").replace(":", "_")
        # Isolated per-node temp dir: TMPDIR and Sage's shared lock paths live inside it,
        # so parallel checks never share temp files, locks, stdout or stderr.
        nd = os.path.join(TMPROOT, safe)
        shutil.rmtree(nd, ignore_errors=True)
        os.makedirs(nd, exist_ok=True)
        env = dict(os.environ)
        env["TMPDIR"] = env["TMP"] = env["TEMP"] = nd
        env["WQ1_ML_LOCK"] = os.path.join(nd, "microloop.lock")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        fo = open(os.path.join(OUT, safe + ".json"), "w")
        fe = open(os.path.join(OUT, safe + ".err"), "w")
        p = subprocess.Popen(cmd_for(node), stdout=fo, stderr=fe, env=env, cwd=None if OUTER_BWRAP else "/root/.sage")
        running[node] = (p, fo, fe, time.time(), nd)
    time.sleep(1)
    for node, (p, fo, fe, st, nd) in list(running.items()):
        if p.poll() is None:
            continue
        fo.close(); fe.close()
        del running[node]
        safe = node.replace("/", "_").replace(":", "_")
        rec = {"node": node}
        try:
            txt = open(os.path.join(OUT, safe + ".json")).read().strip().splitlines()
            rec = json.loads(txt[-1])
        except Exception as e:
            rec = {"node": node, "res": "no output", "error": str(e)}
        err = open(os.path.join(OUT, safe + ".err")).read()
        passed, via = verdict(rec)
        results.append({"node": node, "exit": p.returncode, "passed": passed, "passed_via": via,
                        "wall_secs": round(time.time() - st, 1), "record": rec,
                        "stderr_tail": err[-2000:] if err else "",
                        "node_tmpdir": nd})
        print("DONE", node, "exit", p.returncode, "passed", passed, "via", via, flush=True)
        print("RECORD", json.dumps(rec), flush=True)
        if err:
            print("STDERR", node, err[-2000:], flush=True)

wall = round(time.time() - t0, 1)
summary = {
    "shard": SHARD, "shards": SHARDS, "mode": MODE, "guard": GUARD, "jobs": JOBS,
    "nodes_requested": NODES, "nodes_in_shard": mine,
    "runner": SPECS, "wall_secs": wall, "requested_workers": REQ_WORKERS,
    "passed": sum(1 for r in results if r["passed"]),
    "failed": sum(1 for r in results if not r["passed"]),
    "errors": sum(1 for r in results if r["exit"] != 0 or r["record"].get("res") == "no output"),
    "results": results,
    "note": "Offline candidate report only. Live admission on SageFree still goes through its normal zero-wrong gates.",
}
with open(os.path.join(OUT, "shard-%d-summary.json" % SHARD), "w") as f:
    json.dump(summary, f, indent=1)
print(json.dumps({k: summary[k] for k in ("shard", "mode", "jobs", "wall_secs", "passed", "failed", "errors", "runner")}))
sys.exit(1 if summary["errors"] else 0)
