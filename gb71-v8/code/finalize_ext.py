"""finalize_ext.py V1DIR V2DIR [--drop dom:L,...] (TRK1.2): after build_ext.py - copy v1 panels, drop new nodes whose panel is short (and their dependants),
merge v1 report.json + new rejections into report.json, recompute counts/order/sha in manifest.json. Deterministic, $0."""
import os, sys, json, gzip, shutil, hashlib
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import cs1lib as L
V1, V2 = sys.argv[1], sys.argv[2]
v1 = json.load(open(V1 + "/nodes.json")); nodes = json.load(open(V2 + "/nodes.json")); man = json.load(open(V2 + "/manifest.json"))
ext = json.load(open(V2 + "/report_ext.json")); rep1 = json.load(open(V1 + "/report.json"))
for f in os.listdir(V1 + "/suites"):
    if not os.path.exists(V2 + "/suites/" + f): shutil.copy2(V1 + "/suites/" + f, V2 + "/suites/" + f)
N_PANEL = man["suite_sizes"]["panel"]; drop = {}
# --drop dom:L[,dom:L]: drop that new level and everything above it in the domain (TRK1.2: levels that failed the pre-registered C4 calib-ordering bar)
DROP = dict((x.split(":")[0], int(x.split(":")[1])) for x in (sys.argv[sys.argv.index("--drop") + 1].split(",") if "--drop" in sys.argv else []))
for n, nd in nodes.items():
    if n not in v1 and nd["domain"] in DROP and nd["level"] >= DROP[nd["domain"]]: drop[n] = "C4: %s L%d+ median calib below the level beneath (TRK1.2 bar)" % (nd["domain"], DROP[nd["domain"]])
for n, nd in nodes.items():
    if n in v1: assert nd == v1[n], n   # v1 records identical in content
    elif nd["panel"]["n"] < N_PANEL: drop[n] = "panel %d/%d" % (nd["panel"]["n"], N_PANEL)
ch = True
while ch:
    ch = False
    for n in list(nodes):
        if n in drop or n in v1: continue
        if any(p in drop or p not in nodes for p in nodes[n]["prereqs"]): drop[n] = "prereq dropped"; ch = True
for n, why in drop.items():
    nodes.pop(n, None); ext["new"][n] = dict(ext["new"].get(n, {}), ok=False, why=why)
    try: os.remove(V2 + "/suites/%s.panel.json.gz" % n.replace(":", "_"))
    except OSError: pass
for f in os.listdir(V2 + "/suites"):   # panels of nodes dropped by build_ext's verify stage
    n = f.replace(".panel.json.gz", "").replace("_cs1_", ":cs1_", 1)
    if n not in nodes: os.remove(V2 + "/suites/" + f)
report = dict(rep1); report.update(ext["new"])
order = sorted(nodes, key=lambda n: (nodes[n]["level"] if nodes[n]["domain"] != "grid" else nodes[n]["level"] - 3, nodes[n]["calib"]["enum_evals_median"], n))
assert [n for n in order if n in v1] == [n for n in json.load(open(V1 + "/manifest.json"))["order"] if n in v1], "v1 relative order changed"
c = man["counts"]
c.update(nodes=len(nodes), new=len([n for n in nodes if n not in v1]), heldout=sum(v["heldout"] for v in nodes.values()), trainable=sum(not v["heldout"] for v in nodes.values()),
         rejected=sum(1 for r in report.values() if not r["ok"]), dropped_finalize=len(drop),
         by_domain_level={k: sum(1 for w in nodes.values() if "%s:L%d" % (w["domain"], w["level"]) == k) for k in sorted({"%s:L%d" % (v["domain"], v["level"]) for v in nodes.values()})})
c["new_trainable_by_domain"] = {d: sum(1 for n, w in nodes.items() if n not in v1 and w["domain"] == d and not w["heldout"]) for d in sorted({w["domain"] for w in nodes.values()})}
man["order"] = order; man["code_sha1"]["finalize_ext.py"] = hashlib.sha1(open(os.path.join(HERE, "finalize_ext.py"), "rb").read()).hexdigest()
json.dump(nodes, open(V2 + "/nodes.json", "w"), indent=1); json.dump(report, open(V2 + "/report.json", "w"), indent=1)
man["nodes_sha1"] = hashlib.sha1(open(V2 + "/nodes.json", "rb").read()).hexdigest(); json.dump(man, open(V2 + "/manifest.json", "w"), indent=1)
print(json.dumps({"nodes_sha1": man["nodes_sha1"], "dropped": drop, **{k: c[k] for k in ("nodes", "new", "heldout", "trainable", "rejected", "new_trainable_by_domain")}}, indent=1))
