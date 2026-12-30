"""sc1 (Grok 2026-11-22, AUDIT "SC1"; Dan: "Can we use scripts for more things? ... Figure it out!") - $0 program search for every cs1 family + writer unstarve.
Hooks in wq1.py only (gate, shift check, bridge, cb1.verify, sp1 judge: UNCHANGED).
 A. t0 fallback tier "t0-cs1enum" for cs1 nodes of every domain (list, nlist, str, arith, grid): runs only after the family's existing $0 tier found nothing.
    Source = wq1/sc1_prelib.json (chains found OFFLINE on the box by the same search over the node's own examples only, never its rule) or, if the node
    has no entry, a small live search (cs1enum.search, SC1_LIVE_S s, SC1_LIVE_STATES states). Every program then needs the cross-node false-fit check
    (sc1_xcheck = le1_xcheck rule extended to every cs1 family; grid also lc5_xcheck) -> gate -> shift -> bridge, exactly like lenum/lc5.
 B. requeue: censored nodes in the selection or with a prelib entry get ONE sc1 t0 pass (writer counters NOT reset); active, unserved, non-holdout nodes
    with a prelib entry that are not on the frontier get a t0-ONLY pass (sc1_only; never paid calls; on failure the previous queue entry is restored).
 C. writer unstarve (kill wq1/SC1W_OFF): selection ordered by nodes blocked (store descendants) first; nodes censored at the paid-call/$ limit get ONE
    fresh writer budget; writer drafts ("write" calls) get max_tokens SC1_WRITE_TOK (12000) instead of 6000 (the "tok_out 6000 of 6000" failures).
Kill: touch status/microloop/wq1/SC1_OFF (A+B), status/microloop/wq1/SC1W_OFF (C). Undo: restore wq1.py backup, delete sc1.py/cs1enum.py."""
import json, os, sys, time, random
HERE = os.path.dirname(os.path.abspath(__file__))
LIVE_S = float(os.environ.get("SC1_LIVE_S", "90")); LIVE_STATES = int(os.environ.get("SC1_LIVE_STATES", "120000")); WRITE_TOK = int(os.environ.get("SC1_WRITE_TOK", "12000"))
XK = 30
# MITM1 "Prefrontal Bidirectional Search" (brain label; Grok Wave 2, AUDIT "W2 MITM1 prereg" 2026-11-27): when the forward cs1enum search misses
# (live: no chain within SC1_LIVE_S / SC1_LIVE_STATES; offline prelib: "box search: state cap / time / no chain"), cs1enum.mitm() searches forward
# from the inputs and backward from the outputs through exactly-invertible ops and joins them; the chain then goes through the SAME sc1 xcheck ->
# gate -> shift -> bridge (nothing about the gate changes). Budget MITM1_S (default 20 s) per node, adaptive state halves (40k forward / 40k back),
# well inside the 30 s/node intent; never runs when the forward search already found a chain. Requeue: at most MITM1_MAX (3) eligible nodes per tick
# get ONE t0-only MITM1 pass (sc1_only flow: no paid calls, previous queue entry restored on failure; wq1/mitm1_tried.json).
# On: wq1/MITM1_ON; kill: rm it / touch wq1/MITM1_OFF. State: wq1/mitm1.json.
MITM1_S = float(os.environ.get("SC1_MITM1_S", "20")); MITM1_MAX = 3; MITM1_PASS_S = 150.0   # MITM1.2: per-tick cap for the in-requeue passes
def mitm1_on(W): return os.path.exists(W.Q + "/MITM1_ON") and not os.path.exists(W.Q + "/MITM1_OFF")
def mitm1_skip_ok(why): return any(x in str(why) for x in ("box search: state cap", "box search: time", "box search: no chain", "box search pass2: state cap"))
def mitm1_run(W, node, dom):
    """Prefrontal Bidirectional Search on the node's own examples -> (chain or None, why). Logs the result to wq1/mitm1.json."""
    sys.path.insert(0, HERE); import cs1enum as E
    t = time.time()
    try:
        ex = W.sp1.puzzles(node, "ex", 3, salt=0)
        sols, d, why = E.mitm(ex, dom, budget_s=MITM1_S)
    except Exception as x: sols, why = [], "mitm1 error %s" % repr(x)[:120]
    st = dict(getattr(E, "MITM1_STATS", {}) or {}); chain = list(sols[0]) if sols else None
    try:
        J = W.jload(W.Q + "/mitm1.json", {}) if hasattr(W, "jload") else {}
        J.update(brain="Prefrontal Bidirectional Search", id="MITM1", t=W.now() if hasattr(W, "now") else time.time(), runs=J.get("runs", 0) + 1, found=J.get("found", 0) + bool(chain),
                 last=(J.get("last", []) + [{"node": node, "dom": dom, "chain": chain, "why": why, "secs": round(time.time() - t, 2), "stats": st}])[-50:])
        if hasattr(W, "jsave"): W.jsave(W.Q + "/mitm1.json", J)
    except Exception: pass
    try: W.log({"ev": "mitm1", "node": node, "dom": dom, "chain": chain, "why": why, "secs": round(time.time() - t, 2)})
    except Exception: pass
    return chain, why
def mitm1_tried(W):
    try: return set(json.load(open(W.Q + "/mitm1_tried.json")))
    except Exception: return set()
FAMDOM = {"list": "list", "nlist": "list", "str": "str", "arith": "seq", "grid": "grid"}
def _Q(W): return W.Q
def on(W): return not os.path.exists(W.Q + "/SC1_OFF")
def w_on(W): return not os.path.exists(W.Q + "/SC1W_OFF")
def prelib(W):
    try: return (json.load(open(W.Q + "/sc1_prelib.json")) or {}).get("nodes", {})
    except Exception: return {}
def store(W):
    try: return W.CUR.CS1.store(W.CUR.C)
    except Exception: return None
def cs1_dom(W, node):
    nd = W.CUR.N.get(node) or {}
    if nd.get("kind") == "cs1": return (nd.get("cs1") or {}).get("dom")
    return None
# SC1_XCACHE (grok 2026-12-28): batch cb1.run_batch (40 nodes/call, 25 for grid; per-node fail-safe fallback) + single-family per-process task cache
# (~80 MB max for list, RAM-guarded >= 400 MB MemAvailable, fresh per-process salt). Exact same nodes, k tasks, and fit predicate; zero weakening.
# Kill: touch status/microloop/wq1/SC1_XCACHE_OFF.
_XCACHE = {"key": None, "batches": None}
_XCACHE_SALT = hex(random.SystemRandom().getrandbits(48))
def _mem_avail_mb():
    try:
        for l in open("/proc/meminfo"):
            if l.startswith("MemAvailable:"): return int(l.split()[1]) // 1024
    except Exception: pass
    return 9999
def _build_xbatches(CUR, cb1, L, S, fam, all_fam, k, salt):
    bsz = 25 if fam == "grid" else 40
    batches = []
    for bi in range(0, len(all_fam), bsz):
        chunk = all_fam[bi:bi + bsz]
        btasks, bmeta, per_node = [], [], []
        for n in chunk:
            r = random.Random("le1x|" + salt + "|" + n)
            nd2 = L.cur_node(S["nodes"][n])
            ntasks, nmeta = [], []
            for _ in range(k):
                t, d, sd = L.gen_node(CUR.C, nd2, r.getrandbits(40))
                if t is None: continue
                pr = cb1.probes(t)
                if not pr: continue
                nmeta.append((t, pr, len(ntasks))); ntasks += pr + [t]
            if not ntasks: continue
            off = len(btasks); btasks.extend(ntasks)
            for t, pr, idx in nmeta: bmeta.append((n, t, pr, off + idx))
            per_node.append((n, ntasks, nmeta))
        if btasks: batches.append((btasks, bmeta, per_node))
    return batches
def xcheck(W, src, node, k=None):
    """le1_xcheck rule (8.46-A) for every cs1 family: THE fit predicate (cb1.probes + run_batch + fit_answer + ml.score) on k tasks of every other
    non-held-out cs1 store node of the same family (+ for grid, lc5_xcheck over the active grid nodes). ok only with 0 wrong fits. Fails closed."""
    cb1, ml, CUR = W.cb1, W.ml, W.CUR
    k = XK if k is None else k
    try:
        hold, known = cb1.holdouts()
        if hold is None: return {"ok": False, "why": "holdouts unknown"}
        L = CUR.CS1; S = L.store(CUR.C)
        if not S: return {"ok": False, "why": "cs1 store unavailable"}
        fam = CUR.N[node].get("family")
        all_fam = sorted(n for n, v in S["nodes"].items() if FAMDOM.get(v.get("domain")) == fam and not v.get("heldout") and n not in hold)
        others_n = sum(1 for n in all_fam if n != node)
        use_fast = not os.path.exists(W.Q + "/SC1_XCACHE_OFF")
        fits = wrong = n_t = 0; bad = []
        if use_fast:
            key = (fam, k, len(all_fam), all_fam[0] if all_fam else "", all_fam[-1] if all_fam else "")
            if _XCACHE["key"] == key and _XCACHE["batches"] is not None:
                batches = _XCACHE["batches"]
            else:
                if _XCACHE["batches"] is not None:
                    _XCACHE["key"] = None; _XCACHE["batches"] = None
                    import gc; gc.collect()
                batches = _build_xbatches(CUR, cb1, L, S, fam, all_fam, k, _XCACHE_SALT)
                if _mem_avail_mb() >= 400:
                    _XCACHE["key"] = key; _XCACHE["batches"] = batches
            for btasks, bmeta, per_node in batches:
                outs, w = cb1.run_batch([src], btasks, 120)
                if outs is None or outs[0] is None:
                    # fail-safe fallback: run per-node just like original xcheck
                    for n, ntasks, nmeta in per_node:
                        if n == node: continue
                        o2, w2 = cb1.run_batch([src], ntasks, 120)
                        if o2 is None or o2[0] is None: return {"ok": False, "why": "run failed on %s: %s" % (n, w2)}
                        for t, pr, idx in nmeta:
                            n_t += 1; a = cb1.fit_answer(ml, t, pr, o2[0][idx:idx + len(pr) + 1])
                            if a is None: continue
                            fits += 1
                            if not ml.score(t, a)[0]: wrong += 1; bad.append(n)
                    continue
                for n, t, pr, idx in bmeta:
                    if n == node: continue
                    n_t += 1; a = cb1.fit_answer(ml, t, pr, outs[0][idx:idx + len(pr) + 1])
                    if a is None: continue
                    fits += 1
                    if not ml.score(t, a)[0]: wrong += 1; bad.append(n)
        else:
            others = [n for n in all_fam if n != node]
            r = random.Random("le1x|" + node)
            for n in others:
                tasks, meta = [], []
                nd2 = L.cur_node(S["nodes"][n])
                for _ in range(k):
                    t, d, sd = L.gen_node(CUR.C, nd2, r.getrandbits(40))
                    if t is None: continue
                    pr = cb1.probes(t)
                    if not pr: continue
                    meta.append((t, pr, len(tasks))); tasks += pr + [t]
                if not tasks: continue
                outs, w = cb1.run_batch([src], tasks, 120)
                if outs is None or outs[0] is None: return {"ok": False, "why": "run failed on %s: %s" % (n, w)}
                for t, pr, i in meta:
                    n_t += 1; a = cb1.fit_answer(ml, t, pr, outs[0][i:i + len(pr) + 1])
                    if a is None: continue
                    fits += 1
                    if not ml.score(t, a)[0]: wrong += 1; bad.append(n)
        out = {"ok": wrong == 0 and n_t > 0, "nodes": others_n, "tasks": n_t, "fits": fits, "wrong": wrong, "why": ("wrong fits on %s" % sorted(set(bad))[:5]) if wrong else None}
        if out["ok"] and fam == "grid":
            x5 = W.lc5_xcheck(src, node); out["lc5"] = x5
            if not x5.get("ok"): out.update(ok=False, why="lc5_xcheck: %s" % x5.get("why"))
        return out
    except Exception as ex:
        return {"ok": False, "why": "error %s" % repr(ex)[:120]}
def _xshadow(W, node, dom, chain, src, xr, how):
    """SHADOW ONLY (Dan OK pt532u 2026-12-13): would a tolerance of 1-3 false fits have admitted this chain? LOG ONLY: never changes xr, never returns
    anything the caller uses, never serves/masters. Off unless <wq1>/SC1_XSHADOW_ON exists. Logs to wq1/xshadow.jsonl + W.log ev sc1_xshadow."""
    import os as _o, json as _j, time as _t, re as _r
    if not _o.path.exists(W.Q + "/SC1_XSHADOW_ON") or xr.get("ok"): return
    w = xr.get("wrong") or (xr.get("lc5") or {}).get("wrong") or 0
    if not (1 <= int(w) <= 3): return
    fp = W.Q + "/xshadow.jsonl"; now = _t.time()
    try:
        for l in open(fp):
            e = _j.loads(l)
            if e.get("node") == node and e.get("chain") == chain and now - e.get("t", 0) < 86400: return
    except Exception: pass
    sib = _r.findall(r"'([a-z]+:[A-Za-z0-9_+]+)'", str(xr.get("why") or ""))
    ok, rec = W.gate(node, src)
    e = {"t": now, "node": node, "dom": dom, "how": how, "chain": chain, "false_fits": int(w), "fits": xr.get("fits"), "tasks": xr.get("tasks"),
         "siblings": sib, "why": xr.get("why"), "gate_pass_200": bool(ok), "gate": rec, "would_admit": bool(ok)}
    with open(fp, "a") as f: f.write(_j.dumps(e, default=str) + "\n")
    try: W.log({"ev": "sc1_xshadow", **{k: e[k] for k in ("node", "chain", "false_fits", "siblings", "gate_pass_200", "would_admit")}})
    except Exception: pass

def t0(W, node):
    """-> (src, meta) or (None, why). Called by wq1.t0 only after the family's own $0 tier found nothing."""
    dom = cs1_dom(W, node)
    if not dom: return None, "sc1: not a cs1 node"
    sys.path.insert(0, HERE); import cs1enum as E
    pre = prelib(W).get(node); how = "prelib"
    if pre and pre.get("skip"):
        if not (mitm1_on(W) and mitm1_skip_ok(pre["skip"])): return None, "sc1: offline search/pre-check found no admissible chain (%s)" % pre["skip"]
        chain, mw = mitm1_run(W, node, dom); how = "mitm1"   # MITM1 Prefrontal Bidirectional Search: offline forward search hit its limit
        if not chain: return None, "sc1: offline search/pre-check found no admissible chain (%s); %s" % (pre["skip"], mw)
    elif pre and pre.get("chain"): chain = list(pre["chain"])
    else:
        how = "live"
        ex = W.sp1.puzzles(node, "ex", 3, salt=0)
        pg = _par_get(W, node, ex)   # PAR1: a worker already searched these exact puzzles (flag-gated); else the serial in-process search, unchanged
        sols, d, why = pg if pg else E.search(ex, dom, budget_s=LIVE_S, max_states=LIVE_STATES)
        if not sols:
            if not mitm1_on(W): return None, "sc1 cs1enum: " + why
            chain, mw = mitm1_run(W, node, dom); how = "mitm1"   # MITM1 Prefrontal Bidirectional Search: live forward search missed
            if not chain: return None, "sc1 cs1enum: %s; %s" % (why, mw)
        else: chain = list(sols[0])
    src = E.program_src(dom, chain)
    xr = xcheck(W, src, node); W.log({"ev": "sc1_xcheck", "node": node, "how": how, "chain": chain, **xr})
    try: _xshadow(W, node, dom, chain, src, xr, how)   # SHADOW ONLY, log-only, flag-gated; result ignored
    except Exception: pass
    if not xr.get("ok"): return None, "sc1 cs1enum chain %s falsely fits other nodes (%s) - abstain" % (chain, xr.get("why"))
    return src, {"tier": "t0-cs1enum", "steps": chain, "how": how, "xcheck": xr}
def blocked(W):
    """node -> number of store/live nodes that (transitively) need it (prioritises the writer by what it unblocks)."""
    kids = {}
    S = store(W) or {"nodes": {}}
    allp = {n: list(v.get("prereqs") or []) for n, v in S["nodes"].items()}
    for n, v in W.CUR.N.items(): allp.setdefault(n, list(v.get("prereqs") or []))
    for n, ps in allp.items():
        for p in ps: kids.setdefault(p, set()).add(n)
    memo = {}
    def desc(n, stack=()):
        if n in memo: return memo[n]
        out = set()
        for c in kids.get(n, ()):
            if c in stack: continue
            out.add(c); out |= desc(c, stack + (n,))
        memo[n] = out; return out
    return {n: len(desc(n)) for n in allp}
def paid_limited(e):
    """the target ran out of its per-target paid budget (or a daily sub-budget), not out of ideas"""
    if str(e.get("why") or "").startswith("limit:"): return True
    t1 = [t for t in e.get("tries", []) if t.get("tier") == "t1"]
    w = str(t1[-1].get("why", "")) if t1 else ""
    return e.get("status") == "censored" and ("paid-call limit" in w or "$ limit" in w or "sub-budget" in w)
def requeue(W, qd, sel):
    """B + C. Returns the new selection order. Never raises (fail safe: old selection)."""
    try:
        served = {p["node"] for p in W.cb1.programs(W.ml)}
        hold, known = W.cb1.holdouts()
        pl = prelib(W) if on(W) else {}
        cens = {k for k in sel if (qd.get(k) or {}).get("status") == "censored"}
        if w_on(W):   # C first (it needs the censored status)
            for k in sel:   # C: one fresh writer budget for nodes censored at the per-target paid/$ limit
                e = qd.get(k)
                if e and not e.get("sc1w") and e.get("status") in ("censored", "pending") and paid_limited(e):
                    e.update(status="pending", why=None, next_try=0, paid_calls=0, usd=0.0, wall=0.0, st={}, sc1w=True); W.log({"ev": "sc1w_requeue", "node": k})
        if on(W):
            for k in sel:   # one sc1 t0 pass for censored selected cs1 nodes
                e = qd.get(k)
                if e and k in cens and not e.get("sc1_tried") and cs1_dom(W, k):
                    e.update(status="pending", why=None, next_try=0, t0_done=False, sc1_tried=True); W.log({"ev": "sc1_requeue", "node": k})
            extra = []; done = tried(W)
            for k in sorted(k for k, v in pl.items() if (v or {}).get("chain")):   # t0-only pass for active, unserved, non-holdout, non-frontier nodes with a prelib program
                if k in sel or k in served or k not in W.CUR.N or W.CUR.N[k].get("holdout") or hold is None or k in hold or k not in known: continue
                e = qd.get(k)
                if k in done or (e and (e.get("sc1_tried") or e.get("status") == "served")): continue
                prev = json.loads(json.dumps(e)) if e else None
                qd[k] = dict(e or {"t_add": W.now()}, status="pending", why=None, next_try=0, t0_done=False, sc1_tried=True, sc1_only=True, sc1_prev=prev)
                W.log({"ev": "sc1_requeue_t0only", "node": k}); extra.append(k)
            sel = sel + extra
            if mitm1_on(W):   # MITM1 Prefrontal Bidirectional Search: one t0-only pass for nodes whose forward search hit its limit
                mt = mitm1_tried(W); mx = []
                for k in sorted(k for k, v in pl.items() if mitm1_skip_ok((v or {}).get("skip"))) + [k for k in sel if k in cens]:
                    if len(mx) >= MITM1_MAX: break
                    if k in mt or k in mx or k in served or k not in W.CUR.N or W.CUR.N[k].get("holdout") or hold is None or k in hold or k not in known or not cs1_dom(W, k): continue
                    e = qd.get(k); pe = pl.get(k)
                    if pe is not None and not mitm1_skip_ok(pe.get("skip")): continue   # prelib chain or a non-search skip: MITM1 adds nothing
                    if pe is None and "sc1 cs1enum" not in json.dumps((e or {}).get("tries", [])[-3:]): continue   # censored: only after a live cs1enum miss
                    if e and e.get("status") in ("running", "served", "pending"): continue   # pending nodes reach t0 (and MITM1) in the normal flow
                    prev = json.loads(json.dumps(e)) if e else None
                    qd[k] = dict(e or {"t_add": W.now()}, status="pending", why=None, next_try=0, t0_done=False, sc1_tried=True, sc1_only=True, sc1_prev=prev, mitm1_tried=True)
                    W.log({"ev": "mitm1_requeue", "node": k, "prior": (e or {}).get("status")}); mx.append(k)
                if mx:
                    W.jsave(W.Q + "/mitm1_tried.json", sorted(mt | set(mx))); sel = sel + [k for k in mx if k not in sel]
        if w_on(W):
            b = blocked(W)
            sel = sorted(sel, key=lambda k: -b.get(k, 0))   # stable: ties keep the old (worst accuracy first) order
        if mitm1_on(W):   # MITM1.2 Prefrontal Bidirectional Search: run up to MITM1_MAX pending $0 MITM1 t0-only passes now, <= MITM1_PASS_S seconds
            mp = sorted(k for k, e in qd.items() if (e or {}).get("mitm1_tried") and e.get("sc1_only") and e.get("status") == "pending")[:MITM1_MAX]
            t_stop = time.time() + MITM1_PASS_S; ran = []
            for k in mp:
                if time.time() > t_stop: break
                try: r = W.run_target(qd, k, ["t0"])
                except Exception as x: r = "error"; W.log({"ev": "mitm1_pass_error", "node": k, "err": repr(x)[:200]})
                after(W, qd, k, r); ran.append(k); W.log({"ev": "mitm1_pass", "node": k, "res": r})
                try: W.jsave(W.Q + "/queue.json", qd)
                except Exception: pass
            sel = [k for k in mp if k not in ran] + [k for k in sel if k not in mp]
        try: sel = par_pass(W, qd, sel)   # PAR1 (flag-gated, fail-safe)
        except Exception as x: W.log({"ev": "sc1_par_error", "err": repr(x)[:200]})
        return sel
    except Exception as ex:
        W.log({"ev": "sc1_requeue_error", "err": repr(ex)[:200]}); return sel
# ---- PAR1 (Dan OK pt534u 2026-12-13): cs1enum jobs handed to up to 2 guarded low-priority worker processes (sc1_worker.py). Flag: <wq1>/SC1_PAR_ON (rm = serial, as before;
# SC1_PAR_OFF also disables). A worker that dies/aborts/times out = "not solved this try" (never a wrong answer, nothing cached, nothing marked tried); every chain a worker finds
# still goes through the unchanged t0 -> xcheck -> gate -> shift -> bridge. Workers stop when MemAvailable < PAR_FLOOR MB. Never raises into wq1.
PAR_S = float(os.environ.get("SC1_PAR_S", "60")); PAR_W = int(os.environ.get("SC1_PAR_W", "2")); PAR_FLOOR = float(os.environ.get("SC1_PAR_FLOOR", "1150")); PAR_SUSTAIN = 5.0   # SUST1: guard must stay below the floor this many seconds (the loop tick-start dip is ~3-8 s, and workers are now ~50-80 MB)
PAR_MAX = 4; PAR_PASS_S = 150.0; PAR_TRIES = 3
def par_on(W): return os.path.exists(W.Q + "/SC1_PAR_ON") and not os.path.exists(W.Q + "/SC1_PAR_OFF")
def _memmb():
    try:
        for l in open("/proc/meminfo"):
            if l.startswith("MemAvailable:"): return int(l.split()[1]) // 1024
    except Exception: pass
    return 0
def _exsha(ex):
    import hashlib
    return hashlib.sha1(json.dumps(ex, sort_keys=True, default=str).encode()).hexdigest()[:16]
def _parfile(W, node): return W.Q + "/sc1par/" + str(node).replace(":", "_").replace("/", "_") + ".json"
def _par_get(W, node, ex):
    """cached worker result for the same puzzles -> (sols, d, why), or None (then the caller runs the serial in-process search as before). Never raises."""
    try:
        if not par_on(W): return None
        c = json.load(open(_parfile(W, node)))
        if c.get("sha") != _exsha(ex) or time.time() - c.get("t", 0) > 86400: return None
        if c.get("chain"): return [list(c["chain"])], int(c.get("d") or len(c["chain"])), "par"
        if not str(c.get("why", "")).startswith("time"): return [], int(c.get("d") or 0), c.get("why")   # exhausted / state cap: final, same as the serial search
        return None
    except Exception: return None
def _agents_active():
    """number of running claude/codex CLI processes or wake.sh cycles (idle room_client listeners do not count). Never raises."""
    n = 0
    try:
        me = os.getpid()
        for d in os.listdir("/proc"):
            if not d.isdigit() or int(d) == me: continue
            try:
                comm = open("/proc/%s/comm" % d).read().strip()
                if comm in ("claude", "codex"): n += 1
                elif comm in ("bash", "sh", "node") and "wake.sh" in open("/proc/%s/cmdline" % d).read().replace("\0", " "): n += 1
            except Exception: pass
    except Exception: pass
    return n
def _par_cap(base, nrun, adaptive):
    """PAR1 adaptive worker cap (one job per core overall: 3 cores = our workers + loop/claude/codex). base=2. 3 only when other load is low and no claude/codex cycle is active,
    1 when other load is high. other = loadavg1 - our running workers (lagging) / runnable procs - 1 - our workers (instant). Returns (cap, other_load, other_inst, agents)."""
    if not adaptive: return base, 0.0, 0, 0
    try:
        l1 = float(open("/proc/loadavg").read().split()[0]); pr = int(open("/proc/loadavg").read().split()[3].split("/")[0])
        other = l1 - nrun; inst = pr - 1 - nrun
        ag = _agents_active()
        if other >= 1.5 or inst >= 2 or ag >= 2: cap = 1
        elif other < 0.5 and inst <= 0 and ag == 0: cap = 3
        else: cap = base
        return cap, round(other, 2), inst, ag
    except Exception: return base, 0.0, 0, 0
def par_cfg(W):
    """<wq1>/SC1_PAR_CFG (json {"w": workers, "s": budget_s}) overrides PAR_W / PAR_S per pass; bad/missing file = defaults. Never raises."""
    try:
        c = json.load(open(W.Q + "/SC1_PAR_CFG")); return max(1, min(3, int(c.get("w", PAR_W)))), max(10.0, min(90.0, float(c.get("s", PAR_S)))), bool(c.get("adaptive", False))
    except Exception: return PAR_W, PAR_S, False
def par_run(jobs, workers=None, bud=None, adaptive=False):
    """jobs [(node, dom, ex)] -> {node: result dict}; result has "chain"/"why"/"secs"/"peak_mb" or "aborted". Guarded, low priority, never raises."""
    import subprocess
    workers = workers or PAR_W; bud = bud or PAR_S; stat = {"peak": 0, "caps": [], "other_max": 0.0}; out = {}; pend = list(jobs); run = {}; lo = [10 ** 6]; low_since = [None]; t_stop = time.time() + PAR_PASS_S; t_begin = time.time()   # wait up to 45 s for RAM at the tick-start dip before giving up
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status", "microloop", "wq1", "sc1par_tmp"); os.makedirs(d, exist_ok=True)
    def kill(pr):
        try: pr.kill(); pr.wait(5)
        except Exception: pass
    try:
        while pend or run:
            m = _memmb(); lo[0] = min(lo[0], m)
            low_since[0] = (low_since[0] or time.time()) if m < PAR_FLOOR - 100 else None
            if low_since[0] and time.time() - low_since[0] >= PAR_SUSTAIN:
                for n, (pr, jf, of, t) in list(run.items()): kill(pr); out[n] = {"aborted": "parent mem %d MB" % m}; run.pop(n)
            cap, ol, oi, ag = _par_cap(workers, len(run), adaptive); stat["caps"].append(cap); stat["other_max"] = max(stat["other_max"], ol)
            while pend and len(run) < cap and time.time() < t_stop and _memmb() >= PAR_FLOOR + (0, 200, 300, 400)[min(len(run), 3)] + (0 if len(run) < 2 else 0):   # 2nd worker only if there is room for it
                n, dom, ex = pend.pop(0); jf = "%s/%s.job" % (d, n.replace(":", "_")); of = jf[:-4] + ".out"
                try: os.remove(of)
                except Exception: pass
                json.dump({"dom": dom, "ex": ex}, open(jf, "w"))
                pr = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "sc1_worker.py"), jf, of, str(bud), str(LIVE_STATES), str(PAR_FLOOR), str(PAR_SUSTAIN)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                run[n] = (pr, jf, of, time.time()); stat["peak"] = max(stat["peak"], len(run))
            if pend and not run and (time.time() >= t_stop or (_memmb() < PAR_FLOOR + 250 and time.time() - t_begin > 45)):
                for n, dom, ex in pend: out[n] = {"aborted": "not started (mem/time)"}
                pend = []
            for n, (pr, jf, of, t) in list(run.items()):
                rc = pr.poll()
                if rc is None and time.time() - t > bud + 25: kill(pr); rc = -9
                if rc is None: continue
                try: r = json.load(open(of))
                except Exception: r = {"aborted": "worker died rc=%s" % rc}
                out[n] = r; run.pop(n)
                for f in (jf, of):
                    try: os.remove(f)
                    except Exception: pass
            time.sleep(0.25)
    except Exception as x:
        for n, (pr, jf, of, t) in list(run.items()): kill(pr); out.setdefault(n, {"aborted": "par_run error " + repr(x)[:100]})
        for n, dom, ex in pend: out.setdefault(n, {"aborted": "par_run error"})
    for n, r in out.items(): r["pass_min_mem"] = lo[0]; r["peak_workers"] = stat["peak"]; r["cap_min"] = min(stat["caps"] or [0]); r["cap_max"] = max(stat["caps"] or [0]); r["other_load_max"] = stat["other_max"]
    return out
def par_pass(W, qd, sel):
    """PAR1: before the tick loop, search up to PAR_MAX nodes in the worker pool: (1) time-capped cs1 nodes (one retry), (2) pending live-path cs1 nodes (prefetch).
    Chains found -> cached for t0 (time-capped nodes become a $0 t0-only pass); misses are final only for non-time misses. Returns sel (maybe extended)."""
    if not par_on(W): return sel
    st = {}
    try: st = json.load(open(W.Q + "/sc1par.json"))
    except Exception: pass
    if time.time() < (st.get("_cool") or 0): return sel
    pl = prelib(W); served = {p["node"] for p in W.cb1.programs(W.ml)}; now = time.time(); cand = []
    def ok(k, e):
        return k not in served and k not in pl and k in W.CUR.N and cs1_dom(W, k) and (st.get(k) or {}).get("tries", 0) < PAR_TRIES and not (st.get(k) or {}).get("done")
    for k in sorted(qd):
        e = qd[k] or {}
        if e.get("status") == "censored" and ok(k, e) and "sc1 cs1enum: time" in json.dumps(e.get("tries", [])[-3:]): cand.append((k, "retime"))
    for k in sel:
        e = qd.get(k) or {}
        if e.get("status") == "pending" and not e.get("sc1_only") and e.get("next_try", 0) <= now and ok(k, e) and not os.path.exists(_parfile(W, k)): cand.append((k, "prefetch"))
    jobs = []; role = {}; pw, pb, pad = par_cfg(W)
    for k, r in cand:
        if len(jobs) >= max(PAR_MAX, 2 * pw): break
        try: ex = W.sp1.puzzles(k, "ex", 3, salt=0)
        except Exception: continue
        jobs.append((k, cs1_dom(W, k), ex)); role[k] = (r, _exsha(ex))
    if not jobs: return sel
    t0 = time.time(); res = par_run(jobs, pw, pb, pad); wall = time.time() - t0; mem_abort = False
    os.makedirs(W.Q + "/sc1par", exist_ok=True)
    for k, dom, ex in jobs:
        r = res.get(k) or {"aborted": "no result"}; rl, sha = role[k]; s = st.setdefault(k, {"tries": 0})
        W.log({"ev": "sc1_par", "node": k, "role": rl, "workers": pw, "budget": pb, "wall_pass": round(wall, 1), **{x: r.get(x) for x in ("chain", "d", "why", "secs", "peak_mb", "aborted", "min_mem", "pass_min_mem", "peak_workers", "cap_min", "cap_max", "other_load_max")}})
        if r.get("aborted"):
            ma = "mem" in str(r["aborted"]) or "not started" in str(r["aborted"]); cool = "mem" in str(r["aborted"]) and "not started" not in str(r["aborted"]); s["last"] = r["aborted"]; mem_abort = mem_abort or cool
            if not ma: s["tries"] = s.get("tries", 0) + 1   # RAM aborts only trigger a 10 min cooldown; other failures count toward PAR_TRIES   # NOT solved this try, NOT wrong, nothing cached
            continue
        json.dump({"t": time.time(), "sha": sha, "chain": r.get("chain"), "d": r.get("d"), "why": r.get("why")}, open(_parfile(W, k), "w"))
        s.update(done=True, sha=sha, why=r.get("why"), chain=r.get("chain"), t=time.time())
        if r.get("chain") and rl == "retime":
            e = qd[k]; prev = json.loads(json.dumps(e))
            qd[k] = dict(e, status="pending", why=None, next_try=0, t0_done=False, sc1_tried=True, sc1_only=True, sc1_prev=prev, par1=True)
            W.log({"ev": "sc1_par_requeue", "node": k}); sel = [k] + [x for x in sel if x != k]
    if mem_abort: st["_cool"] = time.time() + 600
    W.jsave(W.Q + "/sc1par.json", st)
    try: W.jsave(W.Q + "/queue.json", qd)
    except Exception: pass
    return sel
def tried(W):
    try: return set(json.load(open(W.Q + "/sc1_tried.json")))
    except Exception: return set()
def mark_tried(W, n):
    t = tried(W); t.add(n); W.jsave(W.Q + "/sc1_tried.json", sorted(t))
def after(W, qd, n, res):
    """t0-only (sc1_only) targets that did not get served go back to their previous queue entry (they stay eligible for the normal writer later)."""
    e = qd.get(n) or {}
    if not e.get("sc1_only"): return
    if res == "deferred": return   # lock busy: stays a pending t0-only target
    mark_tried(W, n)
    if res == "served": e.pop("sc1_prev", None); e.pop("sc1_only", None); return
    prev = e.get("sc1_prev")
    if prev is None: qd.pop(n, None)
    else: qd[n] = dict(prev, sc1_tried=True, sc1_tries=e.get("tries", [])[-3:])
    W.log({"ev": "sc1_t0only_restored", "node": n, "res": res})
def write_tok(W, tok, kind):
    return max(tok, WRITE_TOK) if (kind == "write" and w_on(W)) else tok
