#!/usr/bin/env python3
"""DMN Sweep shard entry for GitHub Actions (Default Mode Network idle-time maintenance).

Reads SHARD / SHARDS / OUT_DIR / DMN_MODE / SAGE_WORKERS from the environment, runs
dmn.py (stress + compress) on this shard's slice of the committed served-library
snapshot, and writes results/shard-<i>-summary.json. Read-only: never mutates served programs.
"""
import gzip, json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dmn

SHARD = int(os.environ.get("SHARD", "0") or 0)
SHARDS = max(1, int(os.environ.get("SHARDS", "1") or 1))
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "results"))
MODE = (os.environ.get("DMN_MODE", "") or "both").strip()
if MODE not in ("stress", "compress", "both"):
    MODE = "both"
try:
    WORKERS = int(os.environ.get("SAGE_WORKERS", "") or 0) or (os.cpu_count() or 1)
except ValueError:
    WORKERS = os.cpu_count() or 1
N_FRESH = int(os.environ.get("DMN_FRESH", "500") or 500)
N_SHIFT = int(os.environ.get("DMN_SHIFT", "500") or 500)

snap = os.path.join(HERE, "dmn_served_snapshot.json")
gz = snap + ".gz"
if not os.path.exists(snap) and os.path.exists(gz):
    snap = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "dmn_served_snapshot.json")
    with gzip.open(gz, "rb") as fi, open(snap, "wb") as fo:
        shutil.copyfileobj(fi, fo)

print("DMN shard", SHARD, "of", SHARDS, "mode", MODE, "workers", WORKERS, "snapshot", os.path.basename(snap), flush=True)
s = dmn.run(snap, MODE, OUT, SHARD, SHARDS, WORKERS, N_FRESH, N_SHIFT)
print(json.dumps({k: v for k, v in s.items() if k != "results"}), flush=True)
sys.exit(1 if s.get("errors") else 0)
