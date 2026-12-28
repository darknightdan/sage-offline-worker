#!/usr/bin/env python3
"""Merge DMN shard summaries into dmn_report.json (offline report only)."""
import glob, json, os, sys
d = sys.argv[1] if len(sys.argv) > 1 else "all-results"
parts = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(d, "**", "shard-*-summary.json"), recursive=True))]
rows = [r for s in parts for r in s.get("results", [])]
mode = parts[0]["mode"] if parts else None
rep = {"dmn_version": parts[0].get("dmn_version") if parts else None, "mode": mode, "shards": len(parts),
       "served_total": parts[0].get("served_total") if parts else None,
       "heldout_dropped": parts[0].get("heldout_dropped") if parts else None,
       "programs": len(rows), "shard_wall_secs": {str(s["shard"]): s["wall_secs"] for s in parts},
       "snapshot_sha256": parts[0].get("snapshot_sha256") if parts else None}
agg = dmn_summary = None
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dmn
agg = dmn.summarize(rows, mode or "both")
rep.update(agg)
stress_findings = [r["stress"] for r in rows if (r.get("stress") or {}).get("status") in ("FAIL_WRONG", "FAIL_LIVE_WRONG", "FLAG", "error", "no generator")]
repl = []
for r in rows:
    c = r.get("compress") or {}
    if c.get("status") == "replacement_found" and c.get("best"):
        b = c["best"]
        repl.append({"node": r["node"], "served_chain": c.get("served_chain"), "served_ops": c.get("served_ops"),
                     "served_src_bytes": c.get("served_src_bytes"), "candidate_chain": b["chain"], "kind": b["kind"],
                     "cand_ops": b["cand_ops"], "cand_src_bytes": b["cand_src_bytes"],
                     "src_bytes_saved": b["src_bytes_saved"], "bytecode_bytes_saved": b["bytecode_bytes_saved"],
                     "more_general": b["more_general"], "extra_answered": b["extra_answered"],
                     "gates_res": b["gates"].get("res"), "fresh": b["gates"].get("fresh"), "cand_src": b["cand_src"]})
repl.sort(key=lambda x: -x["src_bytes_saved"])
rep["stress_findings"] = stress_findings
rep["replacement_candidates"] = repl
rep["note"] = dmn.NOTE
json.dump(rep, open(os.path.join(d, "dmn_report.json"), "w"), indent=1)
print(json.dumps({k: v for k, v in rep.items() if k not in ("replacement_candidates", "stress_findings")}, indent=1))
print("replacement_candidates", len(repl), "stress_findings", len(stress_findings))
