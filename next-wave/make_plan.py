#!/usr/bin/env python3
"""make_plan.py (GB-72): size and group the next wave by skill family, weighted by ACC coverage gaps.
usage: make_plan.py BASE_NODES.json ACC_RECIPE.json OUT_PLAN.json --target-trainable N [--families a,b] [--dry]
- Saturated families (ACC action new_primitives_or_new_family, e.g. arith) get 0.
- Family weights = ACC priority_score (min weight 1 for unsaturated families).
- Within a family, ACC level quotas set the level mix; if ACC gives a family no quota, spread over the
  mid-depth levels the family already uses (generalization sweet spot).
- Levels above the base wave's deepest level in that family are allowed (one level deeper) so candidate pools do not run dry.
- Quotas are VALID nodes (trainable + 20% held out): valid = ceil(trainable / 0.8).
- Yield margin: v8 delivered 1024 of 1374 planned valid (75%); plan valid targets are inflated by 1/0.70.
"""
import json, sys, math, collections
base_nodes = json.load(open(sys.argv[1])); rec = json.load(open(sys.argv[2])); out = sys.argv[3]
def arg(n, d=None): return sys.argv[sys.argv.index(n) + 1] if n in sys.argv else d
TARGET = int(arg("--target-trainable", "1500"))
FAMS = arg("--families", "")
DRY = "--dry" in sys.argv
HOLD = 0.2; YIELD = 0.70
DOMS = ["list", "nlist", "str", "grid", "arith"]
if FAMS: DOMS = [d for d in DOMS if d in FAMS.split(",")]
gaps = {g["domain"]: g for g in rec.get("ranked_gaps", [])}
sat = {d for d, g in gaps.items() if g.get("action") == "new_primitives_or_new_family" or g.get("kind") == "saturation"}
weights = {}
for d in DOMS:
    if d in sat: continue
    weights[d] = max(1.0, float(gaps.get(d, {}).get("priority_score", 1.0)))
# Keep every unsaturated family represented: floor each weight at 15% of the largest gap weight.
if weights:
    fl = 0.15 * max(weights.values())
    weights = {d: max(w, fl) for d, w in weights.items()}
tw = sum(weights.values()) or 1.0
maxlvl = collections.defaultdict(int)
for v in base_nodes.values():
    maxlvl[v["domain"]] = max(maxlvl[v["domain"]], v["level"])
quota_by = collections.defaultdict(dict)
for q in rec.get("domain_level_quotas", []):
    quota_by[q["domain"]][q["level"]] = (q["depth"], q["add_trainable"])
plan = {}; summary = {}
for d in DOMS:
    if d not in weights: continue
    share = TARGET * weights[d] / tw
    valid_need = math.ceil(share / (1 - HOLD) / YIELD)
    # Level mix: productive generalization band (v8 delivered its nodes at list/nlist/str L2-L6 and grid L4-L8;
    # L1 delivered ~0), extended up to two levels past the base wave's deepest level so pools do not run dry.
    band = list(range(4, 9)) if d == "grid" else list(range(2, 7))
    top = max(band[-1], min(maxlvl[d] + 2, band[-1] + 6))
    mix = {l: 1.0 for l in range(band[0], top + 1)}
    # ACC level quotas tilt the mix toward the levels ACC flagged (at most +100% on a level).
    aq = {l: a for l, (dep, a) in quota_by.get(d, {}).items() if a > 0 and l in mix}
    if aq:
        am = max(aq.values())
        for l, a in aq.items(): mix[l] += a / am
    tot = sum(mix.values())
    rows = []
    for l in sorted(mix):
        depth = l if d == "grid" else l + 1
        want = max(1, round(valid_need * mix[l] / tot))
        rows.append([l, depth, want])
    plan[d] = rows
    summary[d] = {"weight": weights[d], "trainable_share": round(share), "valid_planned": sum(r[2] for r in rows)}
if DRY:
    # tiny wave: 2 valid nodes per family on its most productive mid level
    plan = {d: [[r[len(r)//2][0], r[len(r)//2][1], 2]] for d, r in plan.items()}
json.dump(plan, open(out, "w"), indent=1)
print(json.dumps({"target_trainable": TARGET, "dry": DRY, "skipped_saturated": sorted(sat & set(DOMS) | (sat if not FAMS else sat & set(DOMS))), "families": summary, "plan": plan}, indent=1))
