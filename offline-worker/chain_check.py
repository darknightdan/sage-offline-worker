"""Read-only 4-gate check of explicit candidate chains from chain_spec.json.
usage: chain_check.py <node>
"""
import sys, os, json, time
S = os.environ.get("SAGE_DIR", "/root/.sage")
sys.path.insert(0, S)
sys.path.insert(0, S + "/tools")
sys.path.insert(0, S + "/claude/work/exp5445")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inject_check as IC
import cs1enum as CE, curriculum as CUR

def main():
    n = sys.argv[1]
    spec = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "chain_spec.json")))
    chains = spec.get(n) or []
    v5 = json.load(open(S + "/cs1/versions/v5/nodes.json"))
    if n not in CUR.N and n in v5:
        CUR.N[n] = CUR.CS1.cur_node(v5[n])
    dom0 = v5[n]["domain"] if n in v5 else ("arith" if n.startswith("seq:") else n.split(":")[0])
    results = []
    for ch in chains:
        t0 = time.time()
        doms = [d for d, ops in CE.DOM_OPS.items() if all(o in ops for o in ch)]
        dom = dom0 if dom0 in doms else (doms[0] if doms else dom0)
        try:
            r = IC.four(n, CE.program_src(dom, list(ch)))
        except Exception as e:
            r = {"res": "error", "err": repr(e)[:200]}
        results.append({"chain": ch, "dom": dom, "res": r.get("res"), "gate_ok": r.get("gate_ok"), "shift_ok": r.get("shift_ok"), "xcheck": r.get("xcheck"), "fresh": r.get("fresh"), "secs": round(time.time() - t0, 1)})
    passed = [x for x in results if x.get("res") == "PASS" and (not isinstance(x.get("fresh"), list) or x["fresh"][1] == 0) and ((x.get("xcheck") or {}).get("wrong") in (0, None))]
    out = {"node": n, "mode": "chain_check", "results": results, "passed": bool(passed), "res": "PASS" if passed else (results[0]["res"] if results else "no chain"), "fresh": (passed[0].get("fresh") if passed else None)}
    print(json.dumps(out), flush=True)
if __name__ == "__main__":
    main()
