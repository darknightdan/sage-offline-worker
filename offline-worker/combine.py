#!/usr/bin/env python3
"""Combine shard summaries into one report."""
import glob, json, os, sys
d = sys.argv[1] if len(sys.argv) > 1 else "all-results"
parts = []
for p in sorted(glob.glob(os.path.join(d, "**", "shard-*-summary.json"), recursive=True)):
    parts.append(json.load(open(p)))
rows = [r for s in parts for r in s["results"]]
s_mode = parts[0]["mode"] if parts else None
report = {
    "shards": len(parts),
    "mode": parts[0]["mode"] if parts else None,
    "nodes": len(rows),
    "passed": sum(1 for r in rows if r["passed"]),
    "failed": sum(1 for r in rows if not r["passed"]),
    "errors": sum(r["errors"] for r in parts),
    "shard_wall_secs": {str(s["shard"]): s["wall_secs"] for s in parts},
    "runners": [s["runner"] for s in parts],
    "per_node": [{
        "node": r["node"], "passed": r["passed"], "passed_via": r["passed_via"],
        "raw_res": (r["record"].get("raw") or {}).get("res", r["record"].get("res")),
        "raw_fresh": (r["record"].get("raw") or {}).get("fresh"),
        "b1_res": (r["record"].get("b1") or {}).get("res"),
        "b1_fresh": (r["record"].get("b1") or {}).get("fresh"),
        "secs": r["record"].get("secs"), "exit": r["exit"],
        **({
            "domain": r["record"].get("domain"),
            "injected": bool(r["record"].get("injected")),
            "steps": r["record"].get("steps"),
            "prelib_chain": r["record"].get("prelib_chain"),
            "ref_res": (r["record"].get("ref") or {}).get("res"),
            "ref_fresh": (r["record"].get("ref") or {}).get("fresh"),
            "ref_b1_res": (r["record"].get("ref_b1") or {}).get("res"),
            "ref_b1_fresh": (r["record"].get("ref_b1") or {}).get("fresh"),
            "prelib_res": (r["record"].get("prelib") or {}).get("res"),
            "prelib_fresh": (r["record"].get("prelib") or {}).get("fresh"),
            "prelib_b1_res": (r["record"].get("prelib_b1") or {}).get("res"),
            "prelib_b1_fresh": (r["record"].get("prelib_b1") or {}).get("fresh"),
            "b2_res": (r["record"].get("b2") or {}).get("res"),
            "b2_fresh": (r["record"].get("b2") or {}).get("fresh"),
            "b2_rivals": r["record"].get("b2_rivals"),
        } if s_mode in ("v5_check", "unused_check") else {}),
    } for r in rows],
    "note": "Offline candidate report only. SageFree decides live admission through its normal zero-wrong gates.",
}
json.dump(report, open(os.path.join(d, "report.json"), "w"), indent=1)
print(json.dumps(report, indent=1))
