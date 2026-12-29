"""audit_wave.py BASE_DIR NEW_DIR [OUT_DIR]: strict-superset + 0-leakage audit of a next wave (generic audit_v8, GB-71).
Writes wave_audit.json, wave_nodes_compact.json, wave_new_trainable.txt into OUT_DIR. Exit 1 if ALL_PASS is false.
"""
import json, sys, os, hashlib, gzip, collections
sys.path.insert(0, os.environ.get("CODE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "code")))
import cs1lib as L

BASE = sys.argv[1]; NEW = sys.argv[2]; OUTD = sys.argv[3] if len(sys.argv) > 3 else "."
BASE_N = json.load(open(BASE + "/nodes.json")); NEW_N = json.load(open(NEW + "/nodes.json"))
man7 = json.load(open(BASE + "/manifest.json")); man8 = json.load(open(NEW + "/manifest.json"))
res = {}

missing = set(BASE_N) - set(NEW_N)
changed = [n for n in BASE_N if n in NEW_N and BASE_N[n] != NEW_N[n]]
res["BASE_N_nodes"] = len(BASE_N); res["NEW_N_nodes"] = len(NEW_N)
res["BASE_N_missing_in_NEW_N"] = len(missing); res["BASE_N_records_changed"] = len(changed)
ho7 = {n for n, v in BASE_N.items() if v["heldout"]}
ho8_in_BASE_N = {n for n in BASE_N if n in NEW_N and NEW_N[n]["heldout"]}
res["BASE_N_heldout"] = len(ho7); res["BASE_N_heldout_set_unchanged"] = ho7 == ho8_in_BASE_N
res["relative_order_preserved"] = [n for n in man8["order"] if n in BASE_N] == man7["order"]
sha = hashlib.sha1(open(NEW + "/nodes.json", "rb").read()).hexdigest()
res["NEW_N_nodes_sha1"] = sha; res["manifest_sha1_match"] = sha == man8["nodes_sha1"]
res["base_nodes_sha1_matches_BASE_N"] = man8.get("base_nodes_sha1") == man7["nodes_sha1"]

new = [n for n in NEW_N if n not in BASE_N]
new_tr = sorted(n for n in new if not NEW_N[n]["heldout"])
new_ho = sorted(n for n in new if NEW_N[n]["heldout"])
res["new_total"] = len(new); res["new_trainable"] = len(new_tr); res["new_heldout"] = len(new_ho)
fam = collections.defaultdict(lambda: {"trainable": 0, "heldout": 0})
for n in new:
    fam[NEW_N[n]["domain"]]["heldout" if NEW_N[n]["heldout"] else "trainable"] += 1
res["new_by_family"] = dict(sorted(fam.items()))
lvl = collections.Counter((NEW_N[n]["domain"], NEW_N[n]["level"]) for n in new_tr)
res["new_trainable_by_level"] = {f"{d}:L{l}": c for (d, l), c in sorted(lvl.items())}

# panels
miss_pan = [n for n in NEW_N if not os.path.exists(NEW + "/" + NEW_N[n]["panel"]["file"])]
res["missing_panels"] = len(miss_pan)
old_pan_changed = []
for n in BASE_N:
    a = BASE + "/" + BASE_N[n]["panel"]["file"]; b = NEW + "/" + BASE_N[n]["panel"]["file"]
    if not os.path.exists(b) or hashlib.sha1(open(a, "rb").read()).digest() != hashlib.sha1(open(b, "rb").read()).digest():
        old_pan_changed.append(n)
res["BASE_N_panels_changed_or_missing"] = len(old_pan_changed)

# leakage: held-out panel task hashes (all held-out nodes in NEW_N) vs proof/shift seeds of new nodes, and vs new trainable panels
held_hash = set()
for n, nd in NEW_N.items():
    if nd["heldout"]:
        held_hash |= {L.task_hash(t) for t in json.load(gzip.open(NEW + "/" + nd["panel"]["file"], "rt"))}
res["heldout_panel_hashes"] = len(held_hash)
ov_suite = 0; ov_panel_tr = 0; checked = 0
for n in new:
    nd = NEW_N[n]
    seeds = nd["suites"]["proof"]["seeds"] + nd["suites"]["shift"]["seeds"]
    for sd in seeds:
        t = L.gen(nd["domain"], nd["steps"], sd, False)
        if t:
            checked += 1
            if L.task_hash(t) in held_hash: ov_suite += 1
    if not nd["heldout"]:
        ov_panel_tr += len({L.task_hash(t) for t in json.load(gzip.open(NEW + "/" + nd["panel"]["file"], "rt"))} & held_hash)
res["new_suite_tasks_checked"] = checked
res["new_suite_tasks_overlapping_heldout_panels"] = ov_suite
res["new_trainable_panel_tasks_overlapping_heldout_panels"] = ov_panel_tr
# prereqs of new nodes must exist and, for trainable new nodes, be trainable? (record only)
bad_pre = [n for n in new if any(p not in NEW_N for p in NEW_N[n]["prereqs"])]
res["new_nodes_with_missing_prereq"] = len(bad_pre)
res["new_trainable_with_heldout_prereq"] = sum(1 for n in new_tr if any(NEW_N[p]["heldout"] for p in NEW_N[n]["prereqs"]))
res["BASE_N_trainable_with_heldout_prereq"] = sum(1 for n, v in BASE_N.items() if not v["heldout"] and any(BASE_N[p]["heldout"] for p in v["prereqs"] if p in BASE_N))

ok = (not missing and not changed and res["BASE_N_heldout_set_unchanged"] and res["relative_order_preserved"]
      and res["manifest_sha1_match"] and res["base_nodes_sha1_matches_BASE_N"] and not miss_pan and not old_pan_changed
      and ov_suite == 0 and ov_panel_tr == 0 and not bad_pre)
res["ALL_PASS"] = ok
print(json.dumps(res, indent=1))
if not ok: sys.exit(1)
os.makedirs(OUTD, exist_ok=True)
compact = {n: {k: v[k] for k in ("id", "domain", "family", "steps", "level", "prereqs", "heldout")} for n, v in NEW_N.items()}
json.dump(compact, open(os.path.join(OUTD, "wave_nodes_compact.json"), "w"))
open(os.path.join(OUTD, "wave_new_trainable.txt"), "w").write("".join(n + "\n" for n in new_tr))
json.dump(res, open(os.path.join(OUTD, "wave_audit.json"), "w"), indent=1)
