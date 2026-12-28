# Offline Sage worker (GitHub Actions)

This repository holds only the offline worker.

It replays Sage's ladder check (gate, shift, cross-type cross-check, 300 fresh puzzles) on a read-only stripped snapshot, and for grids also tries the exp5445 B1 guard. It only writes JSON reports. It never admits a node. SageFree still decides live admission through its normal zero-wrong gates.

## Files

- `.github/workflows/sage-offline-worker.yml` — manual (`workflow_dispatch`) workflow, no schedule.
- `offline-worker/snapshot-v5.tgz` — stripped read-only snapshot (code + curriculum/ladder data the check reads). No keys, tokens, env files, or credentials.
- `offline-worker/bench_node.py` — the per-node check.
- `offline-worker/run_shard.py` — runs up to `min(nodes in shard, workers)` nodes in parallel. `workers` defaults to all CPU cores (4 on a public 4-core runner); override with `--workers N` or `SAGE_WORKERS`. Each node gets its own temp dir (`TMPDIR`) and lock path, and its own stdout/stderr files.
- `offline-worker/combine.py` — merges shard reports into `report.json`.

## Run a batch

GitHub → Actions → **sage-offline-worker** → **Run workflow**, and fill in:

- `nodes`: comma-separated, e.g. `grid:cs1_40de41a5,grid:cs1_0e6affa4,list:cs1_7c6db3c2`
- `mode`: `b1_check` (default), `bench` (same as b1_check), or `ladder_check` (raw check only, no B1 guard)
- `shards`: 1–8 parallel runners. Nodes are split round-robin.
- `workers`: optional cap on parallel nodes per runner (blank = all cores).

Or from a machine with `gh` logged in:

```bash
gh workflow run sage-offline-worker.yml -R darknightdan/sage-offline-worker \
  -f nodes=grid:cs1_40de41a5,grid:cs1_0e6affa4,list:cs1_7c6db3c2 -f mode=b1_check -f shards=1
```

## Get results

When the run finishes, download the **sage-offline-report** artifact. `report.json` lists each node, whether it passed, whether it passed on the raw check or via B1, fresh counts, and runner specs. Each `sage-offline-shard-N` artifact has the full per-node JSON.

A node counts as passed only if the check says PASS and every wrong-answer count on that path is 0.

## Minutes

The repo is public, so standard GitHub-hosted runners are free and do not count against the private-repo minutes allowance.
