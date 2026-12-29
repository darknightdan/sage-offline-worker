"""wave_check (GB-72): generic next-wave check. Reads base_nodes_compact.json + wave_nodes_compact.json from WAVE_DIR (default: this dir).
Read-only offline 4-gate check of NEW v8 curriculum nodes (v8 nodes injected into CUR.N in memory only).
Runs the unchanged 4 zero-wrong gates (gate, shift_check, sc1.xcheck + lc5_xcheck, 300 fresh: 0 wrong, >= 200 answered).
1) Tries the node's own generator steps (ref).
2) If ref fails ONLY on xcheck (cross-type false fit), builds the B2 rival-abstain guard (same as b2_check) using rival
   node chains from the v5 store plus the v8 store, and re-runs all 4 unchanged gates (up to 3 rounds).
Never writes live files. Outputs one JSON line.
"""
import sys, os, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "offline-worker"))  # b2_check.py lives there
import b2_check as B
CUR, CE = B.CUR, B.CE
S = B.S

def main():
    n = sys.argv[1]; t0 = time.time()
    out = {"node": n, "mode": "wave_check"}
    v5 = json.load(open(S + "/cs1/versions/v5/nodes.json"))
    WD = os.environ.get("WAVE_DIR", HERE)
    v7 = json.load(open(os.path.join(WD, "base_nodes_compact.json")))
    v8 = json.load(open(os.path.join(WD, "wave_nodes_compact.json")))
    if n in v7:
        out["res"] = "not new (in base wave)"; print(json.dumps(out)); return
    s = v8.get(n)
    if not s:
        out["res"] = "unknown node"; print(json.dumps(out)); return
    if s.get("heldout"):
        out["res"] = "heldout (not trainable)"; print(json.dumps(out)); return
    if n not in CUR.N:
        CUR.N[n] = CUR.CS1.cur_node(s); out["injected"] = True
    dom = s["domain"]; steps = list(s["steps"])
    out["domain"] = dom; out["steps"] = steps; out["level"] = s.get("level")
    specs = dict(v5); specs.update(v8)
    try:
        ref = B.four(n, CE.program_src(dom, steps))
    except Exception as e:
        ref = {"res": "error", "err": repr(e)[:300]}
    out["ref"] = B.clean(ref)
    if ref.get("res") == "PASS":
        out["passed"] = True; out["passed_via"] = "ref"
        out["secs"] = round(time.time() - t0, 1)
        print(json.dumps(out)); return
    rivals = []; cur_r = ref; b2_res = None; b2_src = None
    for rnd in range(3):
        if cur_r.get("res") != "cross-type false fit" or not cur_r.get("_x"):
            break
        new_r = B.parse_rivals(cur_r["_x"])
        added = [r for r in new_r if r not in rivals]
        if not added and rnd > 0:
            break
        rivals.extend(added)
        src = B.emit_b2(dom, steps, rivals, specs)
        if src is None:
            break
        try:
            cur_r = B.four(n, src)
        except Exception as e:
            cur_r = {"res": "error", "err": repr(e)[:300]}
        b2_res = B.clean(cur_r); b2_res["rivals"] = list(rivals); b2_res["round"] = rnd + 1
        if cur_r.get("res") == "PASS":
            b2_src = src; break
    if b2_res is not None:
        out["b2"] = b2_res
    if b2_src is not None:
        out["passed"] = True; out["passed_via"] = "b2"; out["b2_rivals"] = list(rivals); out["b2_src"] = b2_src
    else:
        out["passed"] = False; out["passed_via"] = None
    out["secs"] = round(time.time() - t0, 1)
    print(json.dumps(out))

if __name__ == "__main__":
    main()
