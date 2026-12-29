#!/usr/bin/env python3
"""package_wave.py WAVE NODES.json RESULTS_DIR OUT_DIR BASE_COMPACT.json [COMMIT] [RUN]
Package 20-shard wave_check results into verified/failed jsonl (same rules as GB-71 package_v8.py) and write SHA256SUMS."""
import json, glob, collections, sys, os, hashlib
WAVE, NODES, RES, OUTD, BASEC = sys.argv[1:6]
COMMIT = sys.argv[6] if len(sys.argv) > 6 else ""
RUN = sys.argv[7] if len(sys.argv) > 7 else ""
nodes = json.load(open(NODES)); base = json.load(open(BASEC))
recs = {}
for f in glob.glob(os.path.join(RES, "**", "shard-*-summary.json"), recursive=True):
    for r in json.load(open(f))["results"]:
        recs[r["node"]] = r
new_tr = sorted(n for n in nodes if n not in base and not nodes[n]["heldout"])
missing = [n for n in new_tr if n not in recs]
ver, fail = [], []
wrong_total = 0
for n in sorted(recs):
    rr = recs[n]; d = rr["record"]; nd = nodes[n]
    assert not nd["heldout"], n
    if rr.get("passed") and d.get("passed") and d.get("passed_via") in ("ref", "b2"):
        via = d["passed_via"]; g = d[via]; x = g.get("xcheck") or {}; lc5 = x.get("lc5") or {}
        assert g.get("res") == "PASS" and g["fresh"][1] == 0 and g["fresh"][0] >= 200, n
        assert x.get("wrong", 0) == 0 and lc5.get("wrong", 0) == 0, n
        ver.append({
            "pool": "new_%s_trainable" % WAVE, "node": n, "domain": nd["domain"], "level": nd["level"],
            "chain": nd["steps"], "prereqs": nd["prereqs"],
            "source": "%s_generator_steps" % WAVE if via == "ref" else "b2_rival_abstain_guard",
            "passed_via": via, "b2_rivals": d.get("b2_rivals", []) if via == "b2" else [],
            "program_src": d.get("b2_src") if via == "b2" else None,
            "gate_ok": g.get("gate_ok"), "shift_ok": g.get("shift_ok"),
            "fresh_pass": g["fresh"][0], "fresh_wrong": g["fresh"][1], "fresh_n": g.get("fresh_valid", g["fresh"][0]),
            "wrong": 0, "xcheck_ok": x.get("ok"), "xcheck_wrong": x.get("wrong"), "xcheck_fits": x.get("fits"),
            "xcheck_tasks": x.get("tasks"), "lc5_wrong": lc5.get("wrong", 0) if lc5 else 0,
            "snapshot_commit": COMMIT, "run": RUN, "heldout": False})
        if via == "b2": assert ver[-1]["program_src"], n
    else:
        ref = d.get("ref") or {}; b2 = d.get("b2") or {}
        fail.append({"node": n, "domain": nd["domain"], "level": nd["level"], "ref_res": ref.get("res", d.get("res")),
                     "b2_res": b2.get("res"), "run": RUN})
os.makedirs(OUTD, exist_ok=True)
with open(os.path.join(OUTD, "gb72_%s_verified.jsonl" % WAVE), "w") as f:
    for r in ver: f.write(json.dumps(r) + "\n")
with open(os.path.join(OUTD, "gb72_%s_failed.jsonl" % WAVE), "w") as f:
    for r in fail: f.write(json.dumps(r) + "\n")
fam = collections.defaultdict(lambda: [0, 0])
for r in ver: fam[r["domain"]][0] += 1
for r in fail: fam[r["domain"]][1] += 1
summary = {"wave": WAVE, "new_trainable": len(new_tr), "checked": len(recs), "missing_results": len(missing),
           "verified": len(ver), "failed": len(fail), "wrong_total": wrong_total,
           "by_family": {k: {"verified": v[0], "failed": v[1]} for k, v in sorted(fam.items())},
           "via": dict(collections.Counter(r["passed_via"] for r in ver)), "run": RUN, "commit": COMMIT}
json.dump(summary, open(os.path.join(OUTD, "verify_summary.json"), "w"), indent=1)
print(json.dumps(summary, indent=1))
if missing: sys.exit("missing results for %d nodes" % len(missing))
