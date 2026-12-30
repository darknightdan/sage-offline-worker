#!/usr/bin/env python3
"""wq1 - R4 live writer queue (Grok 2026-11-09; Dan: "make the machinery work A-Z first"; AUDIT 7.77).
Turns unsolved frontier nodes into served programs:
  select (live curriculum frontier, non-holdout, no served cb1 program)
  -> writer tier chain: T0 $0 enumerators (livechain for live grid nodes, chainlib for ext1 grid chains)
     -> T1 sp1 program writer (unchanged prompts/parse/revision loop) with model chain voice-deepseek -> free models (Dan: fallback chain DeepSeek -> free)
  -> protected gate UNCHANGED: sp1.play on 50 play puzzles (>= 49) then 200 held-out prove puzzles, Wilson lb >= 0.95 (sp1.puzzles / sp1.play / sp1.wilson_lb)
  -> shift check: fresh 200 (new salt) + shifted 200 (live: gen_node at d = pick_d, as staging/cp2/cp2_reproof.py; ext: ext.gen shifted=True), both lb >= 0.95;
     no shifted generator -> not admitted (fail closed)
  -> store: status/microloop/sp5_wq1/state.json {node: {proved: {...}}} (+ chain record in wq1/chains.json)
  -> bridge: staging/cp2/reproof.json "node|hash" entry -> cb1.verify(with_cp2=True) (cb1's own fresh re-proof, append-only proof.json)
     -> cb1.programs() serves it (cp2 path: only nodes with no sp1/cp1 program) -> pm1/admitted.json (program answers can count toward mastery)
Hard limits: per target (paid calls, $, wall seconds, writer generations) -> only THAT target is censored (queue.json status=censored, reason);
daily sub-budget WQ1_CAP (default $0.25 per MT day) inside the microloop $10 cap (loop spend + wq1 spend + est <= MICROLOOP_CAP) and paid_budget total.
Kill switch: runs only if wq1/ACTIVE exists and wq1/WQ1_OFF does not. Spend: wq1/spend.jsonl (counted by paid_budget total; dir is not sp*-named).
Little-Logic-Model-first (Dan 2026-11-09): the $0 self search over the library vocabulary is ALWAYS tried first; the LLM writer is only a fallback.
Every served program is logged in wq1/programs.jsonl with source "self" or "writer"; `readout` -> wq1/readout.json (self-found share overall + rolling 7 d,
writer calls per new program).
Commands: select | tick [budget_s] | status | readout | uncensor NODE"""
import json, os, sys, time, random, fcntl, hashlib, copy, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("ML_SRC", "/root/.sage")); sys.path.insert(0, HERE)
import microloop as ml, curriculum as CUR, sp1, cb1
import sc1 as SC1   # sc1 (AUDIT SC1, Grok 2026-11-22): $0 cs1enum tier for every cs1 family + writer unstarve; kill wq1/SC1_OFF, wq1/SC1W_OFF
Q = ml.D + "/wq1"; LIBD = ml.D + "/sp5_wq1"; LIB = LIBD + "/state.json"
CAP = float(os.environ.get("WQ1_CAP", "0.25")); EST = float(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "curriculum.json")))["constants"]["wq1"]["est"])   # c8 (AUDIT 8.22)
LIM = {"paid_calls": int(os.environ.get("WQ1_T_CALLS", "8")), "usd": float(os.environ.get("WQ1_T_USD", "0.08")),
       "wall_s": float(os.environ.get("WQ1_T_WALL", "1500")), "t0_fail_ok": 1}
CHAIN = [m for m in os.environ.get("WQ1_CHAIN", "voice-deepseek,free-gemini-flash,free-nemotron-ultra,free-groq-oss-k2").split(",") if m]
TIERS = [t for t in os.environ.get("WQ1_TIERS", "t0,t1").split(",") if t in ("t0", "t1")]
if "t1" in TIERS and TIERS[0] != "t0" and not os.environ.get("WQ1_TEST_WRITER_ONLY"): TIERS = ["t0"] + [t for t in TIERS if t != "t0"]   # self search first, always (test override only)
LOCK = os.environ.get("WQ1_ML_LOCK", "/tmp/microloop.lock")
SHIFT_N, LB = 200, 0.95
def _fq1_bad(e):
    try:
        import fq1; return fq1.bad(e)
    except Exception: return False
def now(): return ml.now()
def jload(p, d):
    try: return json.load(open(p))
    except Exception: return d
def jsave(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True); t = p + ".tmp"; json.dump(o, open(t, "w"), indent=1); os.replace(t, p)
def log(r):
    try: os.makedirs(Q, exist_ok=True); ml.app(Q + "/log.jsonl", dict(r, t_log=now()))
    except Exception: pass   # logging never changes an outcome (acceptance run 1 found a post-bridge log crash)
def on(): return os.path.exists(Q + "/ACTIVE") and not os.path.exists(Q + "/WQ1_OFF")
# ---------------- selection ----------------
def select():
    """frontier, non-holdout nodes with no served program; worst model accuracy first. Never raises -> [] (fail closed)."""
    try:
        eps = ml.jl(ml.D + "/episodes.jsonl"); T = CUR.track(eps, st=copy.deepcopy(CUR.load_state(ml.D)))
        served = {p["node"] for p in cb1.programs(ml)}
        fr = [k for k, v in T.items() if v["state"] == "frontier" and not CUR.N[k].get("holdout") and k not in served]
        return sorted(fr, key=lambda k: (T[k]["acc"] if T[k]["acc"] is not None else -1, k))
    except Exception as e: log({"ev": "select_error", "err": str(e)[:200]}); return []
# e9b (AUDIT 8.32, Dan-delegated 2026-11-13): stuck nodes go to the writer without parking. Kill: wq1/E9B_OFF.
E9B_K = 3; E9B_GAP = 24 * 3600
# e9b2 "Inhibition of Return" for the writer (Grok 2026-12-04 daily audit): e9b re-queued every censored stuck node once per flat 24 h forever,
# bypassing AW1's adaptive cooldown (2026-12-02T04:01Z..12-04T14:30Z: 134 e9b re-queues, 140 censorings, 261 writer calls, 3.9 h, $1.23, 0 programs).
# Now a node e9b already re-queued waits max(24 h, aw1_cool(e9b_n, programs stored since its last e9b re-queue, spare writer budget)):
# 24*3^n h capped 168 h, halved when >= 5 new helper programs exist, halved when >= 50% of the writer sub-budget is spare. First e9b re-queue unchanged.
# Kill: touch wq1/E9B2_OFF (exact old flat 24 h). Gate/judge/sp1 proof/caps unchanged.
def e9b2_on(): return not os.path.exists(Q + "/E9B2_OFF")
def e9b_gap(e, helpers_since=0, spare=1.0):
    n = int(e.get("e9b_n", 0) or 0)
    if not e9b2_on() or n <= 0: return E9B_GAP
    return max(E9B_GAP, aw1_cool(n, helpers_since, spare))
def e9b_on(): return not os.path.exists(Q + "/E9B_OFF")
def e9b_targets():
    """frontier, non-holdout nodes with >= E9B_K token-budget empties since opened, no served own program, no accepted x1b cross program.
    Returns [(node, episodes_consumed, token_budget_empties)] ordered by episodes consumed (desc). Never raises -> [] (fail closed)."""
    try:
        eps = ml.jl(ml.D + "/episodes.jsonl"); T = CUR.track(eps, st=copy.deepcopy(CUR.load_state(ml.D)))
        served = {p["node"] for p in cb1.programs(ml)}
        fr = {k for k, v in T.items() if v["state"] == "frontier" and not CUR.N[k].get("holdout") and k not in served}
        opened = {}
        for r in CUR.CS1.active(ml.D).get("log", []):
            for n in r.get("added", []): opened.setdefault(n, r["t"])
        cnt = {}
        for e in eps:
            k = e.get("cur_node")
            if _fq1_bad(e): continue   # fq1 (AUDIT D1114b.4)
            if k in fr and e.get("cur_slot") in ("frontier", "placement") and e.get("t", "") >= opened.get(k, ""):
                c = cnt.setdefault(k, [0, 0]); c[0] += 1; c[1] += e.get("no_answer_why") == "token_budget"
        X = jload(ml.D + "/cb1/xproof.json", {}); out = []
        for k, (n, tb) in cnt.items():
            if tb < E9B_K: continue
            tail = "|".join((k, cb1.node_def_sha(k), cb1.gen_code_sha(ml, k)))
            if any(kk.count("|") == 3 and kk.split("|", 1)[1] == tail and v.get("ok") for kk, v in X.items()): continue
            out.append((k, n, tb))
        return sorted(out, key=lambda r: (-r[1], r[0]))
    except Exception as e: log({"ev": "e9b_error", "err": str(e)[:200]}); return []
def e9b_requeue(qd):
    """re-queue censored trigger nodes (once per E9B_GAP), per-target counters reset, writer history kept, t0 not re-run. Returns trigger nodes in priority order."""
    out = []
    try: pts = sorted(r.get("t", "") for r in ml.jl(Q + "/programs.jsonl")); spare = max(0.0, 1 - spend_today() / CAP) if CAP > 0 else 0.0   # e9b2
    except Exception: pts, spare = [], 0.0
    for n, n_eps, tb in e9b_targets():
        e = qd.get(n)
        if e is not None and e.get("status") == "censored":
            t9 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e.get("e9b_t", 0))); nh = sum(1 for x in pts if x > t9)   # e9b2: helpers stored since the last e9b re-queue
            if time.time() - e.get("e9b_t", 0) < e9b_gap(e, nh, spare): continue
            e.update(status="pending", why=None, paid_calls=0, usd=0.0, wall=0.0, timeouts=0, next_try=0, e9b_t=time.time(), e9b_n=e.get("e9b_n", 0) + 1, e9b_eps=n_eps, e9b_tb=tb)
            log({"ev": "e9b_requeue", "node": n, "eps": n_eps, "token_budget": tb, "n": e["e9b_n"]})
        out.append(n)
    return out
# ---------------- budget ----------------
def spend_today(): return sum(r.get("cost", 0) for r in ml.jl(Q + "/spend.jsonl") if r.get("mtday") == ml.mtday())
def budget_ok(est):
    try:
        w = spend_today(); cap_ = CAP; loop_cap = float(os.environ.get("MICROLOOP_CAP", "10.00"))
        if os.path.exists(ml.D + "/PO2_ON") and not os.path.exists(ml.D + "/PO2_OFF"):   # PO2 (AUDIT "PO2 prereg"): writer share + all-Sage total of the budget day
            import paid_budget as _pb; T_, WR_ = _pb.po2_caps(); cap_ = min(cap_, WR_); loop_cap = min(loop_cap, T_)
        if w + est > cap_: return False, "wq1 sub-budget $%.2f: spent %.4f" % (cap_, w)
        if ml.spend_today() + w + est > loop_cap: return False, "microloop cap $%.2f incl wq1" % loop_cap
        import paid_budget; ok, why, _ = paid_budget.check("sagefree", est); return ok, "paid_budget: " + why
    except Exception as e: return False, "budget check failed (fail closed): %s" % str(e)[:120]
# ---------------- T1 model chain (replaces sp1._call for this process only) ----------------
CUR_T = {}   # per-target counters of the running target
class TargetLimit(Exception): pass
class TargetTimeout(Exception): pass   # 7.80: a per-target timeout re-queues the node with backoff (max WQ1_TO_MAX retries), it is not a failure
TO_MAX = int(os.environ.get("WQ1_TO_MAX", "3")); TO_BACKOFF = float(os.environ.get("WQ1_TO_BACKOFF_S", "900"))
def _llm(model, msgs, tok, reason):
    import urllib.request, urllib.error
    b = {"model": model, "messages": msgs, "max_tokens": tok, "temperature": 0.7, "num_retries": 0}
    if reason and model not in ml.NO_REASONING_PARAM and model.startswith("voice-deepseek"): b["reasoning_effort"] = "low"
    rq = urllib.request.Request(ml.URL, json.dumps(b).encode(), {"Content-Type": "application/json"})
    try: r = json.load(urllib.request.urlopen(rq, timeout=max(20, min(150, ml.DEADLINE[0] - time.time()))))
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:800]
        if e.code == 429 or "ratelimit" in body.lower().replace(" ", "") or "quota" in body.lower(): raise ml.RateLimited(body)
        raise RuntimeError("HTTP %s %s" % (e.code, body[:200]))
    u = r.get("usage") or {}; pi, po = ml.price(model) if model in ml.PRICE else (1, 1); msg = r["choices"][0]["message"]   # c4 (AUDIT 8.16)
    return (msg.get("content") or ""), u.get("prompt_tokens", 0), u.get("completion_tokens", 0), u.get("prompt_tokens", 0) * pi + u.get("completion_tokens", 0) * po, msg.get("reasoning_content") or ""
def paid(m): return ml.PRICE.get(m, (1, 1)) != (0.0, 0.0)
# PW2 (Grok 2026-12-12, Dan pt520u "reduce api costs"): paid-writer repeat guard. Dec 6-12: 19 of 35 nodes got paid writer calls on >= 2 different days with no program ($1.64 of $2.18).
# A node with paid-writer spend on >= PW2_DAYS EARLIER budget days inside the last 7 d gets no further paid call; its free tiers (t0, OE1, pcb1) and the free chain models still run. DeepSeek stays the last fallback for every other node.
# On: wq1/PW2_ON. Off: touch wq1/PW2_OFF. Any error -> not blocked (old behaviour). Undo: restore backups-grok/wq1.py.*-pw2eg2-pre.
PW2_DAYS = 2; PW2_WIN_S = 7 * 86400; _PW2 = {"sz": -1, "rows": []}
def _pw2_rows():
    p = Q + "/spend.jsonl"; sz = os.path.getsize(p)
    if sz != _PW2["sz"]:
        import calendar; out = []
        with open(p, errors="ignore") as fh:
            for l in fh:
                if '"cost": 0.0,' in l: continue
                try: r = json.loads(l); c = float(r.get("cost") or 0)
                except Exception: continue
                if c > 0: out.append((r.get("node"), r.get("mtday"), calendar.timegm(time.strptime(r["t"][:19], "%Y-%m-%dT%H:%M:%S"))))
        _PW2["rows"] = out; _PW2["sz"] = sz
    return _PW2["rows"]
# PW3 (Grok 2026-12-12, Dan pt522u): 242 of 430 paid writer calls in 7 d ran to the token cap ($2.18 of $2.32). A node whose paid write call hit the cap (tok_out >= 98% of 6000 or 12000) in the
# last 7 d gets no further paid writer call; free tiers and free chain models still run. On: wq1/PW3_ON; kill: touch wq1/PW3_OFF. Error -> not blocked.
_PW3 = {"sz": -1, "rows": []}
def _pw3_rows():
    p = Q + "/spend.jsonl"; sz = os.path.getsize(p)
    if sz != _PW3["sz"]:
        import calendar; out = []
        with open(p, errors="ignore") as fh:
            for l in fh:
                if '"cost": 0.0,' in l: continue
                try: r = json.loads(l); c = float(r.get("cost") or 0); o = int(r.get("tok_out") or 0)
                except Exception: continue
                if c > 0 and (5880 <= o <= 6000 or o >= 11760): out.append((r.get("node"), calendar.timegm(time.strptime(r["t"][:19], "%Y-%m-%dT%H:%M:%S"))))
        _PW3["rows"] = out; _PW3["sz"] = sz
    return _PW3["rows"]
def pw3_blocked(node, rows=None, now_s=None):
    if rows is None and (not os.path.exists(Q + "/PW3_ON") or os.path.exists(Q + "/PW3_OFF")): return False
    try:
        if rows is None: rows = _pw3_rows()
        ns = now_s or time.time()
        return any(n == node and ns - t <= PW2_WIN_S for (n, t) in rows)
    except Exception: return False
def pw2_blocked(node, rows=None, now_s=None, today=None):
    if rows is None and (not os.path.exists(Q + "/PW2_ON") or os.path.exists(Q + "/PW2_OFF")): return False
    try:
        if rows is None: rows = _pw2_rows()
        ns = now_s or time.time(); td = today or ml.mtday()
        return len({d for (n, d, t) in rows if n == node and d != td and ns - t <= PW2_WIN_S}) >= PW2_DAYS
    except Exception: return False
# WQ_DAY (Grok 2026-12-25, Dan >10% waste rule): once today's capped paid queue writes reach WQ_DAY_USD,
# skip further paid writer calls (kind "write") until the Regina day resets. Free chain models still run.
# dn1 and finish calls are unchanged. Kill: touch status/microloop/wq1/WQ_DAY_OFF. Any error -> not blocked.
WQ_DAY_USD = 0.005
def wq_day_blocked(rows=None, day=None):
    if os.path.exists(Q + "/WQ_DAY_OFF"): return False
    try:
        d_ = day or ml.mtday(); spent = 0.0
        if rows is None: rows = ml.jl(Q + "/spend.jsonl")
        for r in rows:
            if r.get("mtday") != d_ or r.get("kind") != "write": continue
            c = float(r.get("cost") or 0)
            if c <= 0: continue
            o = int(r.get("tok_out") or 0)
            if o >= 11400 or 5880 <= o <= 6000:
                spent += c
        return spent >= WQ_DAY_USD
    except Exception:
        return False
def chain_call(node, msgs, tok, kind, reason=True):
    """sp1._call signature. Tier chain DeepSeek -> free; per-target limits raise TargetLimit (censors this target only)."""
    c = CUR_T; why_all = []
    t0_ = time.time()
    tok = SC1.write_tok(sys.modules[__name__], tok, kind)   # sc1 C: writer drafts 6000 -> 12000 tok (kill wq1/SC1W_OFF)
    try: return _chain_call(node, msgs, tok, kind, reason)
    finally: log({"ev": "llm_call", "node": node, "kind": kind, "tok": tok, "ms": int((time.time() - t0_) * 1000), "models": [x[0] for x in c["calls"]][-4:]})   # wx1: per-call instrumentation (6 empties/day at 6000 tok were invisible)
def _chain_call(node, msgs, tok, kind, reason=True):
    c = CUR_T; why_all = []
    if time.time() - c["t0"] > LIM["wall_s"]: raise TargetTimeout("wall %ds" % LIM["wall_s"])
    for m in CHAIN:
        if paid(m):
            if pw3_blocked(node): why_all.append(m + ": pw3 token-cap limit (a paid write on this node hit the token cap in the last 7 d)"); continue   # PW3
            if kind == "write" and wq_day_blocked(): why_all.append(m + ": wq_day limit (capped paid queue writes reached WQ_DAY_USD today)"); continue   # WQ_DAY
            if pw2_blocked(node): why_all.append(m + ": pw2 paid-day limit (paid on %d earlier days in 7 d, no program)" % PW2_DAYS); continue   # PW2
            # per-target paid limit: skip the paid model and fall through to the free models (Dan: DeepSeek -> free); censor only when nothing is left
            _pl, _ul = aw1_limit(node)   # aw1: adaptive per-target paid budget (off -> LIM, unchanged)
            if c["paid_calls"] >= _pl: why_all.append(m + ": target paid-call limit %d" % _pl); continue
            if c["usd"] + EST > _ul: why_all.append(m + ": target $ limit %.2f" % _ul); continue
            ok, why = budget_ok(EST)
            if not ok: why_all.append(m + ": " + why); continue
        if not ml.available([m]): why_all.append(m + ": paused"); continue
        try: a, i, o, cost, rs = _llm(m, msgs, tok, reason)
        except ml.RateLimited: ml.pause_model(m, "429 wq1"); why_all.append(m + ": 429"); continue
        except Exception as x: why_all.append(m + ": " + str(x)[:80]); continue
        finally:
            if paid(m): c["paid_calls"] += 1
        c["usd"] += cost; c["calls"].append(m)
        ml.app(Q + "/spend.jsonl", {"t": now(), "mtday": ml.mtday(), "cost": round(cost, 6), "node": node, "model": m, "tok_out": o, "kind": kind})
        if not a.strip():
            # 7.81: a reasoning model that spends the whole write budget on reasoning returns empty content (finish=length). Hand the reasoning back so
            # sp1.ask runs its cheap non-reasoning FINISH call (2000 tok) with "(my analysis so far)" instead of discarding a paid call and moving on.
            if kind == "write" and (rs or "").strip(): return "", o, rs, None
            why_all.append(m + ": empty"); continue
        return a, o, rs, None
    if why_all and all("limit" in w for w in why_all): raise TargetLimit("; ".join(why_all)[:200])
    return None, 0, "", "; ".join(why_all)[:300] or "no model"
# ---------------- gate (protected, unchanged functions + thresholds) ----------------
def gate(node, src, salt_play=0):
    k, fails, err = sp1.play(src, sp1.puzzles(node, "play", sp1.N_PLAY, salt=salt_play))
    rec = {"play": k, "of": sp1.N_PLAY, "err": err}
    if k < sp1.N_PLAY - 1: return False, rec
    kp, _, e2 = sp1.play(src, sp1.puzzles(node, "prove", sp1.N_PROVE)); lb = sp1.wilson_lb(kp, sp1.N_PROVE)
    rec.update(prove=kp, n=sp1.N_PROVE, lb=round(lb, 3), err2=e2)
    return bool(lb >= sp1.PROVE_LB and not e2), rec
# ---------------- shift check ----------------
def pick_d(node):
    rd = CUR.N[node].get("ref_d") or 1
    for d in (rd + 1, rd + 2, rd - 1):
        if d >= 1 and CUR.gen_node(ml, node, 12345, d)[0] is not None: return d
    return None
def _gen(node, n, salt, d=None, shifted=False):
    import zlib
    out = []; r = random.Random((5 << 40) + salt + zlib.crc32(node.encode()) % 100000); tries = 0
    nd = CUR.N[node]
    while len(out) < n and tries < n * 20:
        tries += 1; s = r.getrandbits(48)
        if nd.get("kind") == "ext1":
            sys.path.insert(0, os.path.join(CUR.HERE, "ext1")); import ext as EXTG
            t = EXTG.gen(nd, s, shifted) if shifted else CUR.gen_node(ml, node, s)[0]
        else: t = CUR.gen_node(ml, node, s, d)[0]
        if t is not None: out.append(t)
    return out
def shift_check(node, src):
    salt = 888000 + random.SystemRandom().randrange(10 ** 6)
    import seqshift as SS   # 7.84: seq nodes without a live shifted generator use seqshift v1 (validated generator, AUDIT 7.83)
    if node in SS.NODES: fresh = _gen(node, SHIFT_N, salt); shift = SS.tasks(node, SHIFT_N, salt + 1); kind = "seqshift v1"
    elif CUR.N[node].get("kind") == "ext1": fresh = _gen(node, SHIFT_N, salt); shift = _gen(node, SHIFT_N, salt + 1, shifted=True); kind = "ext shifted"
    else:
        d1 = pick_d(node); fresh = _gen(node, SHIFT_N, salt); shift = _gen(node, SHIFT_N, salt + 1, d1) if d1 else []; kind = "live d=%s (ref %s)" % (d1, CUR.N[node].get("ref_d"))
    if len(fresh) < SHIFT_N or len(shift) < SHIFT_N: return False, {"kind": kind, "why": "no shifted generator / short (%d,%d)" % (len(fresh), len(shift))}
    kf, _, ef = sp1.play(src, fresh); ks, _, es = sp1.play(src, shift)
    r = {"salt": salt, "kind": kind, "fresh_k": kf, "shift_k": ks, "n": SHIFT_N, "fresh_lb": round(sp1.wilson_lb(kf, SHIFT_N), 3), "shift_lb": round(sp1.wilson_lb(ks, SHIFT_N), 3), "err": ef or es}
    return bool(not r["err"] and r["fresh_lb"] >= LB and r["shift_lb"] >= LB), r
# ---------------- writers ----------------
def lc4_on(): return not os.path.exists(Q + "/LC4_OFF")
def pd1_on(): return not os.path.exists(Q + "/PD1_OFF")   # pd1 (AUDIT D1114c) kill switch   # lc4 (AUDIT 8.35, ...) kill switch
def lc5_on(): return not os.path.exists(Q + "/LC5_OFF")   # lc5 (AUDIT D1114d) kill switch
def x1c_on(): return not os.path.exists(Q + "/X1C_OFF")   # x1c (AUDIT D1114d) kill switch
LC5_BUDGET_S = 180.0
LC5_XK = 30   # tasks per other grid node for the lc5 cross-node false-fit check
_LC5_XCACHE = {"key": None, "batches": None}   # VA1F4: single-process grid lc5_xcheck batch cache
_LC5_XSALT = hex(random.SystemRandom().getrandbits(48))
def lc5_xcheck(src, node, k=None):
    """D1114d: run the lc5 program through THE fit predicate (cb1.fit_answer, leave-one-out probes) on k tasks of every other active,
    non-holdout grid node. ok only if it never fits a task wrongly. Fails closed on any error."""
    import random
    k = LC5_XK if k is None else k
    try:
        hold, known = cb1.holdouts()
        if hold is None: return {"ok": False, "why": "holdouts unknown"}
        all_g = sorted(n for n, v in CUR.N.items() if v.get("family") == "grid" and not v.get("holdout") and n not in hold)
        others_n = sum(1 for n in all_g if n != node)
        key = (k, len(all_g), all_g[0] if all_g else "", all_g[-1] if all_g else "")
        if _LC5_XCACHE["key"] == key and _LC5_XCACHE["batches"] is not None:
            batches = _LC5_XCACHE["batches"]
        else:
            batches = []
            for bi in range(0, len(all_g), 25):
                btasks, bmeta, per_node = [], [], []
                for n in all_g[bi:bi + 25]:
                    r = random.Random("lc5x|" + _LC5_XSALT + "|" + n)
                    ntasks, nmeta = [], []
                    for _ in range(k):
                        t, d, sd = CUR.gen_node(ml, n, r.getrandbits(48))
                        if t is None: continue
                        pr = cb1.probes(t)
                        if not pr: continue
                        nmeta.append((t, pr, len(ntasks))); ntasks += pr + [t]
                    if not ntasks: continue
                    off = len(btasks); btasks.extend(ntasks)
                    for t, pr, idx in nmeta: bmeta.append((n, t, pr, off + idx))
                    per_node.append((n, ntasks, nmeta))
                if btasks: batches.append((btasks, bmeta, per_node))
            _LC5_XCACHE["key"] = key; _LC5_XCACHE["batches"] = batches
        fits = wrong = n_t = 0; bad = []
        for btasks, bmeta, per_node in batches:
            outs, w = cb1.run_batch([src], btasks, 120)
            if outs is None or outs[0] is None:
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
        return {"ok": wrong == 0 and n_t > 0, "nodes": others_n, "tasks": n_t, "fits": fits, "wrong": wrong, "why": ("wrong fits on %s" % sorted(set(bad))[:5]) if wrong else None}
    except Exception as ex:
        return {"ok": False, "why": "error %s" % repr(ex)[:120]}
# sq1 (AUDIT 8.47, Dan-delegated 2026-11-14): seqtpl runs only for nodes listed in wq1/sq1_nodes.json {"nodes": [...]} (each passed the 8.47 offline bars:
# own 2,000 0 wrong, all-seq-node sweep 0 wrong, gate-like + shift + verify). Missing/unreadable file -> off (fail closed). Kill: touch wq1/SQ1_OFF.
def sq1_on(node):
    if os.path.exists(Q + "/SQ1_OFF"): return False
    try: return node in (jload(Q + "/sq1_nodes.json", {}) or {}).get("nodes", [])
    except Exception: return False
# sg1 (AUDIT "SG1/SM1 prereg" 2026-11-27, Dan pt442u "the things we do have a compounding effect"): $0 reuse + 2-step composition of SERVED
# library programs before any paid writer call. Candidates for an unserved node X (same family): every served program as-is, plus G-then-F
# compositions where G is a served program of one of X's prereqs and F is a served program of a prereq or of a 1-op node (both orders tried via the
# pairs). A candidate must solve 6 fresh $0 prescreen puzzles, then goes through the UNCHANGED run_target path: gate (50 play, 200 prove, Wilson lb
# >= 0.95) -> shift check -> bridge. A failed SG1 attempt restores the node's queue entry exactly. Re-tried when the library grew by >= 10.
# Budget: 30 s per node, 240 s per tick. On: wq1/SG1_ON; kill: rm it / touch wq1/SG1_OFF. Log: wq1/sg1.json.
SG1_CAND = {}; SG1_NODE_S = 30.0; SG1_TICK_S = 240.0; SG1_REGROW = 10; SG1_PRE = 6
def sg1_on(): return os.path.exists(Q + "/SG1_ON") and not os.path.exists(Q + "/SG1_OFF")
def sg1_compose(g_src, f_src):
    return ("_GS = %r\n_FS = %r\n"
            "def _load(s):\n    ns = {'__name__': 'sg1_sub'}; exec(s, ns); return ns['solve']\n"
            "_G = _load(_GS); _F = _load(_FS)\n"
            "def solve(task):\n"
            "    tr = [[_G(dict(task, test_in=i)), o] for i, o in task['train']]\n"
            "    if any(m is None for m, _ in tr): return None\n"
            "    mid = _G(task)\n"
            "    return None if mid is None else _F(dict(task, train=tr, test_in=mid))\n") % (g_src, f_src)
def sg1_candidates(node, progs):
    nd = CUR.N.get(node) or {}; fam = nd.get("family")
    lib = [(p["node"], p["src"]) for p in progs if p.get("src") and p["node"] != node and (CUR.N.get(p["node"]) or {}).get("family") == fam]
    out = [("reuse", (n,), s) for n, s in lib]
    if fam in ("list", "str", "grid"):
        by = dict(lib); pre = [p for p in (nd.get("prereqs") or []) if p in by]
        one = [n for n, _ in lib if len((CUR.N.get(n) or {}).get("ops") or []) == 1]
        seen = set()
        for g in pre:
            for f in pre + one:
                for a, b in ((g, f), (f, g)):
                    if a != b and (a, b) not in seen: seen.add((a, b)); out.append(("compose", (a, b), sg1_compose(by[a], by[b])))
    return out
def sg1_find(node, budget_s=None, progs=None):
    """first candidate that solves all SG1_PRE prescreen puzzles -> (src, meta) or (None, why). $0; never raises."""
    try:
        t_stop = time.time() + (SG1_NODE_S if budget_s is None else budget_s)
        progs = cb1.programs(ml) if progs is None else progs
        tasks = sp1.puzzles(node, "play", SG1_PRE, salt=4242)
        if not tasks: return None, "sg1: no prescreen puzzles"
        if sm2_on():   # SM2 Synaptic Shape Map (Association Cortex): same candidate set, shape-first top-k then one batched pass over the rest; fit re-confirmed by sp1.play
            import sm2; return sm2.find(sys.modules[__name__], node, sg1_candidates(node, progs), tasks, max(1.0, t_stop - time.time()))
        n = 0
        for kind, frm, src in sg1_candidates(node, progs):
            if time.time() > t_stop: return None, "sg1: time after %d candidates" % n
            n += 1; k, _, err = sp1.play(src, tasks)
            if k == len(tasks): return src, {"tier": "t0-sg1", "sg1": kind, "from": list(frm), "tried": n}
        return None, "sg1: no fit in %d candidates" % n
    except Exception as x: return None, "sg1 error: " + repr(x)[:120]
# SG2 Semantic Transfer Sweeper (Grok 2026-11-27, AUDIT "W4 USL1/SG2 prereg"): when same-family SG1 finds nothing, usl1.find wraps FP1-shortlisted
# proven programs of ANOTHER family in a USL1 Semantic Cortex view adapter (str_chars, str_words, grid_rows, grid_cols, grid_cells, list_row1) as a
# standalone target-family solve(task), prescreens 6 $0 puzzles, runs the cross-node false-fit check (sc1.xcheck, 0 wrong fits), then the SAME
# run_target path (gate 50/200 lb >= 0.95 -> shift -> bridge). Own regrow clock (sg2_lib). <= SG2_NODE_S per node inside SG1's tick budget.
# On: wq1/SG2_ON + cs1/USL1_ON; kill: wq1/SG2_OFF or cs1/USL1_OFF. Log: wq1/sg2.json, ev sg1 kind usl1 (meta usl1_adapter / usl1_source_family kept in the library).
SG2_NODE_S = 20.0
def sg2_on(): return os.path.exists(Q + "/SG2_ON") and not os.path.exists(Q + "/SG2_OFF")
def sm2_on(): return os.path.exists(Q + "/SM2_ON") and not os.path.exists(Q + "/SM2_OFF")   # SM2 Synaptic Shape Map (AUDIT GB-12b SM2 prereg) kill switch
def sg2_find(node, budget_s, progs):
    try:
        import usl1; return usl1.find(sys.modules[__name__], node, budget_s, progs)
    except Exception as x: return None, "sg2 error: " + repr(x)[:120]
def sg1_sweep(qd, sel, t_stop):
    """try SG1 on unserved pending/censored targets whose last SG1 look predates >= SG1_REGROW new library programs. {node: result}."""
    res = {}
    if not sg1_on(): return res
    try:
        progs = cb1.programs(ml); L = len(progs); served = {p["node"] for p in progs}; t_end = min(t_stop, time.time() + SG1_TICK_S)
        for n in sel:
            if time.time() > t_end: break
            e = qd.get(n)
            if n in served or (e and e.get("status") not in ("pending", "censored")): continue
            do1 = not (e and L - e.get("sg1_lib", -10 ** 9) < SG1_REGROW)
            do2 = sg2_on() and not (e and L - e.get("sg2_lib", -10 ** 9) < SG1_REGROW)   # SG2 Semantic Transfer Sweeper: own regrow clock
            if not (do1 or do2): continue
            src, meta = sg1_find(n, min(SG1_NODE_S, max(1.0, t_end - time.time())), progs) if do1 else (None, "sg1: library unchanged")
            m1 = meta; s2done = False
            if src is None and do2 and time.time() < t_end:
                src, meta = sg2_find(n, min(SG2_NODE_S, max(1.0, t_end - time.time())), progs); s2done = "time" not in str(meta)
                if src is None: meta = "%s; %s" % (m1, meta)
            if e is None: e = qd[n] = {"status": "pending", "t_add": now()}
            if src is None:
                if do1 and "time after" not in str(m1): e.update(sg1_lib=L, sg1_t=now())
                if s2done: e.update(sg2_lib=L)
                res[n] = "nofit"; continue
            prev = json.loads(json.dumps(e)); e["t0_done"] = False; SG1_CAND[n] = (src, meta)
            try: r = run_target(qd, n, ["t0"])
            finally: SG1_CAND.pop(n, None)
            if sm2_on() and isinstance(meta, dict) and meta.get("tier") == "t0-sg1":   # SM2 Hebbian synapse update (confirmed serve +1, gate failure -1)
                try: import sm2; sm2.reinforce(sys.modules[__name__], n, meta.get("from") or [], r == "served")
                except Exception: pass
                if r == "served":   # SM2L Shape-Language Learner (Synaptic Plasticity): retrain per-family weights every N confirmed solves; kill wq1/SM2L_OFF
                    try: import sm2; sm2.maybe_retrain(sys.modules[__name__])
                    except Exception: pass
            if r != "served": qd[n] = dict(prev, sg1_lib=L, sg1_t=now(), sg1_last=r, **({"sg2_lib": L} if meta.get("tier") == "t0-sg2" else {}))
            res[n] = "sg1:" + r; log({"ev": "sg1", "node": n, "res": r, "kind": meta.get("sg1"), "from": meta.get("from"), "usl1_adapter": meta.get("usl1_adapter")})
        st = jload(Q + "/sg1.json", {"served": [], "tries": 0})
        st.update(t=now(), library=L, tries=st.get("tries", 0) + len(res), last=res, served=(st.get("served", []) + [k for k, v in res.items() if v == "sg1:served"])[-200:])
        jsave(Q + "/sg1.json", st)
    except Exception as x: log({"ev": "sg1_error", "err": repr(x)[:200]})
    return res
def t0(node):
    if node in SG1_CAND: return SG1_CAND[node]   # sg1: candidate found by sg1_sweep (same gate/shift/bridge follow in run_target)
    return _t0_sc1(node)
def _t0_sc1(node):
    """sc1 (AUDIT SC1): cs1 nodes with an offline-found chain (wq1/sc1_prelib.json) try t0-cs1enum first, else the family's own $0 tier first and
    t0-cs1enum (live search) only when it found nothing. Same xcheck -> gate -> shift -> bridge for every tier."""
    W = sys.modules[__name__]
    if not (SC1.on(W) and SC1.cs1_dom(W, node)): return _t0_base(node)
    if node in SC1.prelib(W):
        s2, m2 = SC1.t0(W, node)
        if s2: return s2, m2
        if _VA1_ONLY[0]: return None, m2   # VA1F4: staged VA1 chain failed xcheck; skip 60s lenum/lc5 fallback
        src, meta = _t0_base(node)
        return (src, meta) if src else (None, "%s; %s" % (m2, meta))
    src, meta = _t0_base(node)
    if src: return src, meta
    s2, m2 = SC1.t0(W, node)
    return (s2, m2) if s2 else (None, "%s; %s" % (meta, m2))
def _t0_base(node):
    """$0 tier. returns (src, meta) or (None, why)."""
    ex = sp1.puzzles(node, "ex", 3, salt=0); nd = CUR.N[node]
    if nd.get("kind") == "ext1":
        import chainlib as CL
        steps = None
        for t in ex:
            s, why = CL.writer_enum(t, 4)
            if s is None or (steps is not None and s != steps): return None, "chainlib: " + (why if s is None else "examples disagree")
            steps = s
        return CL.chain_src(steps), {"tier": "t0-chainlib", "steps": steps}
    if nd.get("family") == "grid":
        import livechain as LC
        src, sets, why = LC.write(ex)
        if src: return src, {"tier": "t0-livechain", "sets": sets}
        if lc4_on():   # lc4 (AUDIT 8.35, Dan-delegated 2026-11-13): depth <= 4 chains, repeated op types, invert; only where livechain finds nothing
            import lc4
            s4, st4, w4 = lc4.write(ex)
            if s4: return s4, {"tier": "t0-lc4", "structs": st4}
            why = why + "; " + w4
            if lc5_on():   # lc5 (Grok 2026-11-14, AUDIT D1114d): depth-5 chains, state-deduplicated search; only where lc4 finds nothing
                import lc5
                s5, st5, w5 = lc5.write(ex, budget_s=LC5_BUDGET_S)
                if s5:
                    xr = lc5_xcheck(s5, node)   # D1114d bar: 0 false fits on every other active grid node, checked BEFORE serving (stricter than live x1b)
                    log({"ev": "lc5_xcheck", "node": node, **xr})
                    if xr.get("ok"): return s5, {"tier": "t0-lc5", "structs": st5, "xcheck": xr}
                    w5 = "lc5 found a chain but it falsely fits other grid nodes (%s) - abstain" % xr.get("why")
                why = why + "; " + w5
        return None, "livechain: " + why
    if nd.get("family") == "seq" and not os.path.exists(Q + "/E3_OFF"):   # e3 (AUDIT 8.11): $0 arithmetic-chain enumerator; same gate + shift check as every tier
        steps, why = seq_enum(ex)
        if steps: return seq_src(steps), {"tier": "t0-seqenum", "steps": steps}
        if sq1_on(node):   # sq1 (AUDIT 8.47, Dan-delegated 2026-11-14): $0 sequence-structure search, only after seqenum finds nothing, only for nodes that passed the 8.47 offline bars
            import seqtpl
            s5, st5, w5 = seqtpl.write(ex)
            if s5: return s5, {"tier": "t0-seqtpl", "structs": st5}
            why = why + "; " + w5
        return None, "seqenum: " + why
    if nd.get("family") in ("list", "str") and not os.path.exists(Q + "/LE1_OFF"):   # le1 (AUDIT 8.46 staged): $0 list/str chain search (lenum.py); same gate + shift check
        import lenum as LE
        src, steps, why = LE.write(ex)
        if not src: return None, why
        xr = le1_xcheck(src, node)   # 8.46-A: 0 wrong fits on every other trainable list/str cs1 node of the family, checked BEFORE serving
        log({"ev": "le1_xcheck", "node": node, **xr})
        if not xr.get("ok"): return None, "lenum chain %s falsely fits other %s nodes (%s) - abstain" % (steps, nd.get("family"), xr.get("why"))
        return src, {"tier": "t0-lenum", "steps": steps, "xcheck": xr}
    return None, "no free enumerator for family %s" % nd.get("family")
LE1_XK = 30   # 8.46-A: tasks per other list/str node for the le1 cross-node false-fit check
def le1_xcheck(src, node, k=None):
    """8.46-A (lc5_xcheck rule for list/str): run the lenum program through THE fit predicate (cb1.probes + run_batch + fit_answer + ml.score) on k tasks of
    every other trainable (non-held-out) cs1 node of the same family. ok only if it never fits a task wrongly. Fails closed on any error."""
    import random
    k = LE1_XK if k is None else k
    try:
        hold, known = cb1.holdouts()
        if hold is None: return {"ok": False, "why": "holdouts unknown"}
        L = CUR.CS1; S = L.store(CUR.C)
        if not S: return {"ok": False, "why": "cs1 store unavailable"}
        fam = CUR.N[node].get("family"); dom_fam = {"list": "list", "nlist": "list", "str": "str"}
        others = sorted(n for n, v in S["nodes"].items() if dom_fam.get(v.get("domain")) == fam and not v.get("heldout") and n != node and n not in hold)
        r = random.Random("le1x|" + node); fits = wrong = n_t = 0; bad = []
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
        return {"ok": wrong == 0 and n_t > 0, "nodes": len(others), "tasks": n_t, "fits": fits, "wrong": wrong, "why": ("wrong fits on %s" % sorted(set(bad))[:5]) if wrong else None}
    except Exception as ex:
        return {"ok": False, "why": "error %s" % repr(ex)[:120]}
# e3 (AUDIT 8.11): exhaustive search over short chains of integer step functions x -> f(x). Sees only the solved examples
# (shown + answer), never the node's rule. Primitives: +k / -k (k 1..24), *2, *3, x - digitsum(x), x + digitsum(x). Depth <= 3 over all
# primitives, depth 4 over the 8 core ones; no two additive steps in a row (they merge). Returns the SHORTEST chain that reproduces every
# transition of every example; refuses if two shortest chains predict different answers on the examples' last terms (ambiguous).
def _e3_ds(x): return sum(int(c) for c in str(abs(x)))
E3_ADD = [("add", k) for k in range(1, 25)] + [("add", -k) for k in range(1, 25)]
E3_NL = [("mul", 2), ("mul", 3), ("sds", 0), ("dsum", 0)]
E3_CORE = [("add", 3), ("add", 7), ("add", 11), ("add", -4)] + E3_NL
def _e3_ap(steps, x):
    for op, k in steps:
        if op == "add": x = x + k
        elif op == "mul": x = x * k
        elif op == "sds": x = x - _e3_ds(x)
        else: x = x + _e3_ds(x)
        if abs(x) > 10 ** 15: return None
    return x
def _e3_chains(prims, depth):
    if depth == 0: yield []; return
    for c in _e3_chains(prims, depth - 1):
        for q in prims:
            if c and c[-1][0] == "add" and q[0] == "add": continue
            yield c + [q]
def seq_enum(ex, budget_s=20.0):
    try:
        seqs = [list(t["shown"]) + list(t["answer"]) for t in ex]
        if not seqs or any(len(q) < 4 or not all(isinstance(v, int) for v in q) for q in seqs): return None, "bad examples"
        pairs = [(a, b) for q in seqs for a, b in zip(q, q[1:])]; t0_ = time.time()
        for depth, prims in ((1, E3_ADD + E3_NL), (2, E3_ADD + E3_NL), (3, E3_ADD + E3_NL), (4, E3_CORE)):
            hits = []
            for c in _e3_chains(prims, depth):
                if time.time() - t0_ > budget_s: return None, "time"
                if all(_e3_ap(c, a) == b for a, b in pairs): hits.append(c)
            if hits:
                pred = {tuple(_e3_ap(c, q[-1]) for q in seqs) for c in hits}
                return (hits[0], "ok") if len(pred) == 1 else (None, "ambiguous at depth %d (%d chains)" % (depth, len(hits)))
        return None, "no chain up to depth 4"
    except Exception as x: return None, "error " + str(x)[:80]
def seq_src(steps):
    return ("STEPS = %r\n" % [list(s) for s in steps] +
            "def _ds(x): return sum(int(c) for c in str(abs(x)))\n"
            "def _ap(x):\n"
            "    for op, k in STEPS:\n"
            "        if op == 'add': x = x + k\n"
            "        elif op == 'mul': x = x * k\n"
            "        elif op == 'sds': x = x - _ds(x)\n"
            "        else: x = x + _ds(x)\n"
            "    return x\n"
            "def solve(t):\n"
            "    x = t['shown'][-1]; out = []\n"
            "    for _ in range(3): x = _ap(x); out.append(x)\n"
            "    return out\n")
def t1(node, st):
    """sp1 writer loop (prompt/parse/revisions unchanged), model chain via chain_call. returns (src, meta) or (None, why)."""
    sp1._call = chain_call; sp1.P = Q
    while True:
        r = sp1.step(st, node)
        s = st[node]
        if r == "proved": return s["proved"]["src"], {"tier": "t1-writer", "models": list(CUR_T["calls"]), "lesson": s["proved"]["lesson"], "proved": s["proved"]}
        if r == "done": return None, "writer exhausted (3 generations)"
        if r == "skip late": raise TargetTimeout("tick time budget (skip late)")
        if r.startswith("skip"): return None, r
# ---------------- bridge ----------------
class LockBusy(Exception): pass   # lock wait is not a target failure: the target stays pending (never censored for it)
BRIDGE_LOCK = os.environ.get("WQ1_BRIDGE_LOCK", "/tmp/wq1_bridge.lock")   # GB47_BRIDGE_LOCK
class MLock:
    def __init__(self, path=None): self.path = path or LOCK
    def __enter__(self):
        self.f = open(self.path, "a+"); t = time.time()
        while True:
            try: fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB); return self
            except OSError:
                if time.time() - t > float(os.environ.get("WQ1_LOCK_WAIT", "400")): raise LockBusy("lock busy: " + self.path)
                time.sleep(2)
    def __exit__(self, *a): fcntl.flock(self.f, fcntl.LOCK_UN); self.f.close()
def _bridge_lock(): return LOCK if os.path.exists(Q + "/BRIDGE_MLOCK_ON") else BRIDGE_LOCK
def bridge(node, src, proved, shift, meta):
    h = cb1.sha(src)
    with MLock(_bridge_lock()):
        hold, known = cb1.holdouts()
        if hold is None or node in hold or node not in known: return False, "holdout/unknown node (fail closed)"
        prev = jload(cb1.P + "/proof.json", {}).get(h) if x1c_on() else None
        if prev and prev.get("ok") and prev.get("node") != node:   # x1c (Grok 2026-11-14, AUDIT D1114d): this exact program is already proved for another node, so
            p = {"hash": h, "node": prev["node"], "src": src}     # cb1.verify skips it ("verify failed None"); prove it for THIS node with the live cross-node rule (x1b) instead
            r = cb1.x1_check(ml, p, node); r["prog_node"] = prev["node"]; r["by"] = "wq1-x1c"
            if "why" in r: return False, "x1c: %s" % r["why"]
            with MLock(LOCK): cb1.x1_save(cb1.x1_key(ml, p, node), r)   # xproof.json shared with microloop/cb1
            if not r.get("ok"): return False, "x1c cross-proof failed (fits %s correct %s)" % (r.get("fits"), r.get("correct"))
            return True, {"hash": h, "verify": {"k": r.get("fits"), "x1c": True, "prog_node": prev["node"]}}
        _pr = cb1.jload(cb1.P + "/proof.json", {})   # VA1F5: load once under MLock instead of 2600x in comprehension (~20s -> ~0.1s/node)
        _rp0 = jload(cb1.CP2_REPROOF, {})
        cb1._RP_SNAP[0] = _rp0
        try: pending = [(n, tag) for n, tag, p in cb1.candidates(False, True) if cb1.is_cp2(tag) and cb1.sha(p["src"]) not in _pr and cb1.cp2_reproof_ok(n, cb1.sha(p["src"]))]
        finally: cb1._RP_SNAP[0] = None
        if pending: return False, "other unverified cp2 programs pending %s (fail closed)" % pending[:3]
        lib = jload(LIB, {}); lib[node] = {"proved": dict(proved, src=src, lesson=meta.get("lesson", ""), tier=meta["tier"]), "meta": {k: v for k, v in meta.items() if k not in ("proved",)}}
        jsave(LIB, lib)
        rp = _rp0; rp["%s|%s" % (node, h)] = dict(shift, node=node, hash=h, src_tag="sp5_wq1", in_live=node in CUR.N, ok=True, t=now(), by="wq1")
        jsave(cb1.CP2_REPROOF, rp)
        cb1._RP_SNAP[0] = rp   # VA1F5: consistent snapshot just written under MLock (eliminates 1100+ jload calls inside cb1.verify)
        try: out = cb1.verify(with_cp2=True)
        finally: cb1._RP_SNAP[0] = None
        rec = (out or {}).get(node)
        if not rec or not rec.get("ok"):
            return False, "cb1 verify failed %s" % rec
        served = {p["node"]: p for p in cb1.programs(ml)}
        if node not in served or served[node]["hash"] != h: return False, "verified but not served (another source owns the node?)"
        a = jload(ml.D + "/pm1/admitted.json", None)
        if a is not None and node not in a["nodes"]:
            a["nodes"].append(node); a.setdefault("hashes", {})[node] = h if isinstance(a.get("hashes"), dict) else None; a.setdefault("log", []).append({"t": now(), "node": node, "by": "wq1"})
            jsave(ml.D + "/pm1/admitted.json", a)
        return True, {"hash": h, "verify": rec}
# ---------------- queue tick ----------------
def censor(qd, node, why):
    qd[node].update(status="censored", why=why, t_end=now()); log({"ev": "censored", "node": node, "why": why})
# aw1 (AUDIT "AW1 prereg" 2026-11-27, Dan pt438u "The word": writer retry + per-target budget become self-regulating ranges). Default OFF.
# Budget: paid calls per target = clip(round(3 + 3*min(1, log2(1+b)/4) + 6*p), 2, 12); b = store/live nodes it (transitively) unblocks (sc1.blocked),
# p = best draft play score so far (max k / N_PLAY in sp1 hist), re-read before every paid call; $ per target = max(0.08, 0.01 * calls).
# Censored nodes are not dead: retried after cool = max(6 h, min(168 h, 24 h * 3^n) * (0.5 if >= 5 new library programs since its last try) *
# (0.5 if >= 50% of today's writer sub-budget is spare)), n = earlier aw1 retries; at most AW1_MAX per tick, highest impact first, only while
# >= 25% of the sub-budget is spare; a retry re-runs the $0 t0 search first, then a fresh writer. $3/day writer + loop caps unchanged.
# State: wq1/aw1.json. On: wq1/AW1_ON; kill: rm it / touch wq1/AW1_OFF.
AW1_B = [None]; AW1_LOG = {"caps": {}, "cool": {}, "requeued": []}; AW1_MAX = 2
def aw1_on(): return os.path.exists(Q + "/AW1_ON") and not os.path.exists(Q + "/AW1_OFF")
def aw1_impact(node):
    if AW1_B[0] is None:
        try: AW1_B[0] = SC1.blocked(sys.modules[__name__])
        except Exception: AW1_B[0] = {}
    return int(AW1_B[0].get(node, 0))
def aw1_progress(s):
    try:
        n = int(getattr(sp1, "N_PLAY", 0) or 20); ks = [h[2] for h in (s or {}).get("hist", []) if isinstance(h[2], (int, float))]
        return max(0.0, min(1.0, max(ks) / float(n))) if ks else 0.0
    except Exception: return 0.0
def aw1_budget(b, p):
    import math
    return int(max(2, min(12, round(3 + 3 * min(1.0, math.log2(1 + max(0, b)) / 4) + 6 * max(0.0, min(1.0, p))))))
def aw1_limit(node):
    if not aw1_on(): return LIM["paid_calls"], LIM["usd"]
    try:
        b = aw1_impact(node); p = aw1_progress((CUR_T.get("st") or {}).get(node)); cap = aw1_budget(b, p)
        AW1_LOG["caps"][node] = {"impact": b, "progress": round(p, 3), "cap": cap, "used": CUR_T.get("paid_calls", 0)}
        return cap, max(LIM["usd"], 0.01 * cap)
    except Exception: return LIM["paid_calls"], LIM["usd"]
def aw1_cool(n, new_helpers, spare):
    return max(6.0, min(168.0, 24.0 * 3 ** n) * (0.5 if new_helpers >= 5 else 1.0) * (0.5 if spare >= 0.5 else 1.0)) * 3600
def aw1_requeue(qd, sel, max_n=None):
    max_n = AW1_MAX if max_n is None else max_n; out = []
    try:
        import bisect, calendar
        ts = sorted(r.get("t", "") for r in ml.jl(Q + "/programs.jsonl"))
        spare = max(0.0, 1 - spend_today() / CAP) if CAP > 0 else 0.0; AW1_LOG["spare"] = round(spare, 3); AW1_LOG["library"] = len(ts)
        cands = []
        for k in sel:
            e = qd.get(k)
            if not e or e.get("status") != "censored" or not e.get("t_end"): continue
            try: te = calendar.timegm(time.strptime(e["t_end"], "%Y-%m-%dT%H:%M:%SZ"))
            except Exception: continue
            nh = len(ts) - bisect.bisect_right(ts, e["t_end"]); due = te + aw1_cool(e.get("aw1_n", 0), nh, spare)
            AW1_LOG["cool"][k] = {"n": e.get("aw1_n", 0), "new_helpers": nh, "due_in_h": round((due - time.time()) / 3600, 1)}
            if time.time() >= due: cands.append(k)
        if spare < 0.25: return []
        for k in sorted(cands, key=lambda k: -aw1_impact(k))[:max_n]:
            e = qd[k]; n = e.get("aw1_n", 0) + 1
            e.update(status="pending", why=None, next_try=0, paid_calls=0, usd=0.0, wall=0.0, timeouts=0, t0_done=False, st={}, aw1_n=n, aw1_t=now())
            log({"ev": "aw1_requeue", "node": k, "n": n, "impact": aw1_impact(k), "new_helpers": AW1_LOG["cool"][k]["new_helpers"]}); out.append(k)
        AW1_LOG["requeued"] = out; return out
    except Exception as x: log({"ev": "aw1_error", "err": repr(x)[:200]}); return out
def aw1_save(qd):
    try:
        cool = sorted(AW1_LOG.get("cool", {}).items(), key=lambda kv: kv[1]["due_in_h"])
        jsave(Q + "/aw1.json", {"t": now(), "spare": AW1_LOG.get("spare"), "library": AW1_LOG.get("library"), "requeued": AW1_LOG.get("requeued", []),
              "censored": sum(1 for v in qd.values() if v.get("status") == "censored"), "caps": AW1_LOG.get("caps", {}),
              "cool_soonest": dict(cool[:10]), "due_now": sum(1 for _, v in cool if v["due_in_h"] <= 0),
              "formula": {"budget": "clip(round(3+3*min(1,log2(1+b)/4)+6*p),2,12)", "usd": "max(0.08,0.01*calls)",
                          "cool_h": "max(6, min(168, 24*3^n) * (0.5 if new_helpers>=5) * (0.5 if spare>=0.5))", "max_per_tick": AW1_MAX, "min_spare": 0.25}})
    except Exception: pass
# DN1 Diagnostic Cortex (Grok 2026-11-27, AUDIT "W5 DN1/TD1 prereg"): once per cs1 node, a 500-token structured diagnostic call (same chain_call
# limits / budget / ledger, kind "dn1") narrows the op vocabulary for a $0 cs1enum + MITM1 search right before the first paid writer tier; a chain
# still needs sc1.xcheck + the unchanged gate -> shift -> bridge; anything else falls through to the unchanged writer. Kill: wq1/DN1_OFF (DN1_ON required).
def dn1_on(): return os.path.exists(Q + "/DN1_ON") and not os.path.exists(Q + "/DN1_OFF")
def dn1_tiers(tiers, node, e):
    try:
        if not dn1_on() or e.get("dn1_done") or not SC1.cs1_dom(sys.modules[__name__], node): return list(tiers)
    except Exception: return list(tiers)
    return [x for t in tiers for x in (["dn1", t] if t == "t1" else [t])]
def run_target(qd, node, tiers):
    e = qd[node]; e["status"] = "running"; e.setdefault("tries", []); st = e.setdefault("st", {})
    CUR_T.clear(); CUR_T.update(t0=time.time() - e.get("wall", 0), paid_calls=e.get("paid_calls", 0), usd=e.get("usd", 0.0), calls=[]); CUR_T["st"] = st
    try:
        for tier in dn1_tiers(tiers, node, e):
            if tier == "t0":
                if e.get("t0_done") and (e.get("lc4_tried") or not lc4_on() or CUR.N[node].get("family") != "grid"): continue   # lc4 (AUDIT 8.35, ...): one new t0 pass per grid node
                src, meta = t0(node); e["t0_done"] = True; e["lc4_tried"] = lc4_on()
                if src is None: e["tries"].append({"tier": "t0", "why": meta}); continue
                ok, g = gate(node, src); e["tries"].append({"tier": meta["tier"], "gate": g})
                if not ok: continue
                proved = {"t": now(), "k": g["prove"], "n": g["n"], "lb": g["lb"]}
            elif tier == "dn1":   # DN1 Diagnostic Cortex
                e["dn1_done"] = True
                import dn1; src, meta = dn1.try_node(sys.modules[__name__], node)
                if src is None: e["tries"].append({"tier": "dn1", "why": meta}); continue
                ok, g = gate(node, src); e["tries"].append({"tier": meta["tier"], "gate": g})
                if not ok: continue
                proved = {"t": now(), "k": g["prove"], "n": g["n"], "lb": g["lb"]}
            else:
                src, meta = t1(node, st)
                if src is None: e["tries"].append({"tier": "t1", "why": meta}); continue
                proved = {k: meta["proved"][k] for k in ("t", "k", "n", "lb")}; g = {"prove": proved["k"], "lb": proved["lb"]}
            ok, sh = shift_check(node, src); e["tries"].append({"tier": meta["tier"], "shift": sh})
            if not ok: continue
            ok, br = bridge(node, src, proved, sh, meta); e["tries"].append({"tier": meta["tier"], "bridge": br})
            if ok:
                src_kind = "self" if meta["tier"].startswith("t0") else "writer"
                e.update(status="served", hash=br["hash"], tier=meta["tier"], source=src_kind, t_end=now())
                rec = {"t": now(), "node": node, "hash": br["hash"], "tier": meta["tier"], "source": src_kind, "writer_calls": e.get("writer_calls", 0) + len(CUR_T["calls"]),
                       "paid_calls": CUR_T["paid_calls"], "usd": round(CUR_T["usd"], 6), "verify_k": br["verify"].get("k")}
                try: ml.app(Q + "/programs.jsonl", rec)
                except Exception as x: e["record_err"] = str(x)[:120]
                log(dict(rec, ev="served")); return "served"
        lw = str(e["tries"][-1].get("why", "")) if e["tries"] else ""
        if e9b_on() and any(w in lw for w in ("wq1 sub-budget", "microloop cap", "paid_budget")):   # e9b (AUDIT 8.32, ...): a daily-budget skip is not a target failure
            e["status"] = "pending"; e["next_try"] = time.time() + 3600; e["deferred"] = e.get("deferred", 0) + 1; log({"ev": "e9b_deferred_budget", "node": node, "why": lw[:200]}); return "deferred"
        pm = [m for m in CHAIN if paid(m) and (m + ": paused") in lw] if pd1_on() else []
        if pm:   # pd1 (Grok 2026-11-14, AUDIT D1114c): the paid writer was paused (e.g. DeepSeek out of balance) -> not a target failure; retry after the pause
            u = max([float((ml.pauses().get(m) or {}).get("until", 0)) for m in pm] + [time.time() + 600])
            e.update(status="pending", next_try=u + 60, forced=True); e["deferred"] = e.get("deferred", 0) + 1
            log({"ev": "pd1_deferred_paused", "node": node, "models": pm, "next_try": u + 60}); return "deferred"
        censor(qd, node, "all tiers failed"); return "censored"
    except TargetLimit as x: censor(qd, node, "limit: " + str(x)); return "censored"
    except TargetTimeout as x:
        e["timeouts"] = e.get("timeouts", 0) + 1; e["_reset_wall"] = True
        if e["timeouts"] > TO_MAX: censor(qd, node, "timeout x%d: %s" % (e["timeouts"], x)); return "censored"
        e["status"] = "pending"; e["next_try"] = time.time() + TO_BACKOFF * 2 ** (e["timeouts"] - 1)
        log({"ev": "requeued_timeout", "node": node, "why": str(x), "timeouts": e["timeouts"], "next_try_in_s": TO_BACKOFF * 2 ** (e["timeouts"] - 1)}); return "requeued"
    except LockBusy as x: e["status"] = "pending"; e.setdefault("deferred", 0); e["deferred"] += 1; e["t0_done"] = False; log({"ev": "deferred", "node": node, "why": str(x)}); return "deferred"
    except Exception as x: censor(qd, node, "error: " + (type(x).__name__ + ": " + str(x))[:200]); log({"ev": "error", "node": node, "tb": traceback.format_exc()[-800:]}); return "censored"
    finally:
        e["writer_calls"] = e.get("writer_calls", 0) + len(CUR_T.get("calls", [])); CUR_T["calls"] = []
        e["wall"] = 0.0 if e.pop("_reset_wall", False) else round(time.time() - CUR_T.get("t0", time.time()), 1); e["paid_calls"] = CUR_T.get("paid_calls", 0); e["usd"] = round(CUR_T.get("usd", 0.0), 6)
def readout(now_ts=None):
    """Little-Logic-Model-first metric (Dan 2026-11-09): share of new served programs found by the $0 self search vs drafted by the LLM writer,
    overall and rolling 7 days, plus writer calls per new program. Written to wq1/readout.json."""
    import datetime
    rows = ml.jl(Q + "/programs.jsonl"); now_ts = now_ts or time.time()
    def ts(r):
        try: return datetime.datetime.strptime(r["t"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
        except Exception: return 0
    def agg(rs):
        n = len(rs); s = sum(1 for r in rs if r.get("source") == "self"); c = sum(r.get("writer_calls", 0) for r in rs)
        return {"new_programs": n, "self_found": s, "writer_drafted": n - s, "self_share": round(s / n, 3) if n else None,
                "usd": round(sum(r.get("usd", 0) for r in rs), 4)}
    qd = jload(Q + "/queue.json", {}); cens = [k for k, v in qd.items() if v.get("status") == "censored"]
    sp = ml.jl(Q + "/spend.jsonl")   # writer calls counted from the spend ledger (survives uncensor; includes calls on targets that never got a program)
    def wc(rs, prs):
        n = len(prs); return {"writer_calls": len(rs), "writer_calls_per_new_program": round(len(rs) / n, 2) if n else None, "writer_usd": round(sum(r.get("cost", 0) for r in rs), 4)}
    w7 = [r for r in sp if now_ts - ts(r) <= 7 * 86400]; p7 = [r for r in rows if now_ts - ts(r) <= 7 * 86400]
    tot_calls = len(sp)
    out = {"t": now(), "overall": dict(agg(rows), **wc(sp, rows)), "rolling_7d": dict(agg(p7), **wc(w7, p7)),
           "censored": len(cens), "writer_calls_all_targets": tot_calls, "spend_today": round(spend_today(), 4), "cap": CAP}
    os.makedirs(Q, exist_ok=True); jsave(Q + "/readout.json", out); return out
# lc4s (AUDIT 8.43, Dan-delegated 2026-11-14): every eligible stuck node gets the $0 self-search (t0: livechain + LC4 for grid, seqenum for seq), not only select().
# Eligible: grid/seq, not held-out, >= LC4S_K token-budget empties in non-probe episodes since the node opened, no served own program, no accepted x1b borrowed
# program, not in the live queue flow (pending/running/served), and not yet tried by this search code (code fingerprint in wq1/lc4s.json). t0 only (no writer,
# no spend). Round-robin, most empties first, at most LC4S_MAX nodes and LC4S_CAP_S seconds per tick. A failed node is put back exactly as it was.
# Kill: touch wq1/LC4S_OFF. Undo: restore backups-grok/wq1.py.<TS>-lc4s-pre.
LC4S_K, LC4S_MAX, LC4S_CAP_S = 3, 4, 180
def lc4s_on(): return not os.path.exists(Q + "/LC4S_OFF")
def lc4s_code_sha():
    h = hashlib.sha1()
    for f in ("lc4.py", "livechain.py", "wq1.py", "lenum.py", "seqtpl.py", "seqshift.py", "lc5.py"):   # sq1 (AUDIT 8.47, ...): new search code -> stuck nodes tried once more   # le1 (AUDIT 8.46): lenum code in the lc4s fingerprint
        try: h.update(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb").read())
        except Exception: h.update(f.encode())
    return h.hexdigest()[:12]
def lc4s_targets(qd, eps=None):
    """[(node, token_empties)] most empties first. Never raises -> [] (fail closed)."""
    try:
        eps = eps if eps is not None else ml.jl(ml.D + "/episodes.jsonl"); served = {p["node"] for p in cb1.programs(ml)}
        opened = {}
        for r in CUR.CS1.active(ml.D).get("log", []):
            for n in r.get("added", []): opened.setdefault(n, r["t"])
        cnt = {}
        for e in eps:
            k = e.get("cur_node"); nd = CUR.N.get(k)
            if _fq1_bad(e): continue   # fq1 (AUDIT D1114b.4)
            if not nd or nd.get("holdout") or nd.get("family") not in ("grid", "seq", "list", "str") or e.get("cur_slot") == "probe": continue   # le1: lc4s sweeps list/str too
            if e.get("no_answer_why") == "token_budget" and e.get("t", "") >= opened.get(k, ""): cnt[k] = cnt.get(k, 0) + 1
        X = jload(ml.D + "/cb1/xproof.json", {}); done = jload(Q + "/lc4s.json", {}); sha = lc4s_code_sha(); out = []
        for k, tb in cnt.items():
            if tb < LC4S_K or k in served: continue
            if (qd.get(k) or {}).get("status") in ("pending", "running", "served"): continue
            if (done.get(k) or {}).get("sha") == sha: continue
            tail = "|".join((k, cb1.node_def_sha(k), cb1.gen_code_sha(ml, k)))
            if any(kk.count("|") == 3 and kk.split("|", 1)[1] == tail and v.get("ok") for kk, v in X.items()): continue
            out.append((k, tb))
        return sorted(out, key=lambda x: (-x[1], x[0]))
    except Exception as e: log({"ev": "lc4s_error", "err": str(e)[:200]}); return []
def lc4s_pass(qd, t_stop):
    res = {}; done = jload(Q + "/lc4s.json", {}); sha = lc4s_code_sha()
    for k, tb in lc4s_targets(qd)[:LC4S_MAX]:
        if time.time() > t_stop: break
        prior = copy.deepcopy(qd.get(k)); e = dict(prior or {"t_add": now()}); e.update(status="pending", next_try=0, t0_done=False, lc4_tried=False); qd[k] = e
        log({"ev": "lc4s_try", "node": k, "token_empties": tb, "prior": (prior or {}).get("status")})
        r = run_target(qd, k, ["t0"])
        if r != "served":
            if prior is None: qd.pop(k, None)
            else: prior["lc4_tried"] = True; qd[k] = prior
        done[k] = {"t": now(), "sha": sha, "res": r, "token_empties": tb}; jsave(Q + "/lc4s.json", done); jsave(Q + "/queue.json", qd); res[k] = r
    return res
# VA1F (grok 2026-12-28, Dan pt603u bottlenecks): staged, offline-verified VA1 nodes (queue entry va1 + sc1_only + pending, chain in sc1_prelib)
# are admitted FIRST in every writer tick, before the SG1 sweep and before stuck / paid writer retries that were holding the tick (and /tmp/wq1.lock).
# SAME path as the normal sc1 t0-only pass: run_target(qd, n, ["t0"]) -> prelib chain -> xcheck (+lc5 for grid) -> gate -> shift -> bridge, then SC1.after.
# t0-only, so never a paid call. A node that does not get served is put back pending + sc1_only + va1 with a 30 min retry gap (never left open to the paid writer).
# Kill: touch status/microloop/wq1/VA1F_OFF.
VA1F_RETRY_S = 1800   # GB62: 30 min retry (was 21600/6h)
_VA1_ONLY = [False]   # VA1F4
# GB70_BURST_LOCK (grok 2026-12-28): hold /tmp/wq1.lock in short per-candidate bursts so PCB1 / ladder / deploy can run between candidates.
# Serialization of each candidate gate + queue.json mutation is unchanged; queue.json is reloaded after re-acquiring the lock.
# Kill switch: touch status/microloop/wq1/BURST_LOCK_OFF (falls back to holding /tmp/wq1.lock for the whole tick).
# GB70_BURST_LOCK_V2: uses the fd inherited from cron's outer 'flock -n /tmp/wq1.lock' (a new fd would deadlock on it),
# and a tick-owner lock so a second cron tick cannot start while this tick has released /tmp/wq1.lock between candidates.
WQ1_LOCK = os.environ.get("WQ1_LOCK", "/tmp/wq1.lock")
WQ1_TICK_OWNER = os.environ.get("WQ1_TICK_OWNER", "/tmp/wq1.burst_tick.lock")
WQ1_YIELD_S = float(os.environ.get("WQ1_YIELD_S", "1.5"))
_WL = {"fd": None, "inherited": False, "held": False, "depth": 0, "owner": None, "log": []}
def burst_lock_on(): return not os.path.exists(Q + "/BURST_LOCK_OFF")
def _wl_find_inherited():
    try: st = os.stat(WQ1_LOCK)
    except OSError: return None
    for name in os.listdir("/proc/self/fd"):
        try: s = os.stat("/proc/self/fd/" + name)
        except OSError: continue
        if s.st_ino == st.st_ino and s.st_dev == st.st_dev and int(name) > 2:
            return int(name)
    return None
def _wl_setup():
    if _WL["fd"] is not None: return
    fd = _wl_find_inherited()
    if fd is not None:
        _WL.update(fd=fd, inherited=True, held=True)   # cron's outer flock holds it for us at start
    else:
        _WL.update(fd=os.open(WQ1_LOCK, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o644), inherited=False, held=False)
def _wl_acquire():
    _wl_setup()
    if not _WL["held"]:
        fcntl.flock(_WL["fd"], fcntl.LOCK_EX); _WL["held"] = True
def _wl_release():
    if _WL["fd"] is not None and _WL["held"]:
        fcntl.flock(_WL["fd"], fcntl.LOCK_UN); _WL["held"] = False
class _WLock:
    def __init__(self, path=None): pass
    def __enter__(self):
        if _WL["depth"] == 0: _wl_acquire()
        _WL["depth"] += 1
        return self
    def __exit__(self, *a):
        _WL["depth"] -= 1
        if _WL["depth"] == 0 and burst_lock_on(): _wl_release()
        return False
def _tick_owner_claim():
    """-> True if this process is the only burst tick. On failure releases the inherited outer lock."""
    fd = os.open(WQ1_TICK_OWNER, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        _wl_setup(); _wl_release()
        return False
    _WL["owner"] = fd
    return True
def _wq_yield(t_end=None):
    if not burst_lock_on(): return
    if _WL["held"]: _wl_release()   # make sure the gap is really unlocked
    time.sleep(WQ1_YIELD_S)
    # If within 12s of an even-minute :00 boundary (when pcb1_build.py cron fires with LOCK_NB), wait until :03 so PCB1 sees the lock free.
    rem = 120.0 - (time.time() % 120.0)
    if rem <= 12.0:
        w = rem + 3.0
        if t_end is None or time.time() + w < t_end:
            time.sleep(w)
def va1_front(qd, sel, t_end, res):
    """returns sel without the VA1 nodes handled here. Never raises (fail safe: old selection)."""
    try:
        if os.path.exists(Q + "/VA1F_OFF"): return sel
        try: pl = SC1.prelib(sys.modules[__name__])
        except Exception: pl = {}
        served = set()
        try:
            for l in open(Q + "/programs.jsonl"):
                try:
                    e = json.loads(l)
                    if (e.get("verify_k") or 0) > 0 and e.get("node"): served.add(e["node"])
                except Exception: pass
        except Exception: return sel
        now_ = time.time()
        try: va1_act = set(json.load(open(os.path.join(os.path.dirname(Q), "cs1", "ACTIVE.json"))).get("nodes") or [])   # VA1F3
        except Exception: va1_act = None   # VA1F3: unreadable ACTIVE -> old behaviour
        ready = sorted(n for n, e in qd.items() if isinstance(e, dict) and e.get("va1") and e.get("sc1_only") and e.get("status") == "pending"
                       and n not in served and (pl.get(n) or {}).get("chain") and (e.get("va1_next") or 0) <= now_
                       and (va1_act is None or n in va1_act))   # VA1F3: skip prestaged nodes not yet activated (they only KeyError in gen_node)
        if not ready: return sel
        handled = set()
        for i_n, n in enumerate(ready):
            if time.time() > t_end: break
            if i_n > 0: _wq_yield(t_end)
            if time.time() > t_end: break
            with _WLock():
                if time.time() > t_end: break
                qd_live = jload(Q + "/queue.json", {})
                if n not in qd_live or served_now(n): continue
                e = qd_live[n]
                if not (isinstance(e, dict) and e.get("va1") and e.get("sc1_only") and e.get("status") == "pending"): continue
                e["t0_done"] = False
                ts = time.time()
                _VA1_ONLY[0] = True
                try: r = run_target(qd_live, n, ["t0"])
                except Exception as x: r = "error"; log({"ev": "va1_front_error", "node": n, "err": repr(x)[:200]})
                finally: _VA1_ONLY[0] = False
                SC1.after(sys.modules[__name__], qd_live, n, r)
                if r != "served" and not served_now(n):  # VA1F2
                    cur = qd_live.get(n)
                    if cur is None or cur.get("status") not in ("served",):
                        base = dict(cur) if isinstance(cur, dict) else {}
                        base.update(status="pending", why=None, sc1_only=True, va1=True, t0_done=False, va1_next=time.time() + VA1F_RETRY_S)
                        qd_live[n] = base
                handled.add(n)
                res[n] = "va1:" + str(r)
                ee = qd_live.get(n) or {}
                log({"ev": "va1_front", "node": n, "res": r, "secs": round(time.time() - ts, 1), "paid_calls": ee.get("paid_calls"), "usd": ee.get("usd")})
                jsave(Q + "/queue.json", qd_live)
                qd.clear(); qd.update(qd_live)
        return [k for k in sel if k not in handled]
    except Exception as x:
        try: log({"ev": "va1_front_error", "err": repr(x)[:200]})
        except Exception: pass
        return sel
def served_now(n):
    try:
        for l in open(Q + "/programs.jsonl"):
            if n in l:
                try:
                    e = json.loads(l)
                    if e.get("node") == n and (e.get("verify_k") or 0) > 0: return True
                except Exception: pass
    except Exception: pass
    return False
def tick(budget_s=840, nodes=None):
    if not on(): print("wq1 off (no ACTIVE or WQ1_OFF)"); return {"off": True}
    if nodes is None and burst_lock_on() and not _tick_owner_claim():
        log({"ev": "gb70_tick_skip", "why": "another burst tick owns the tick-owner lock"})
        print(json.dumps({"skip": "gb70 another tick running"})); return {"skip": True}
    if nodes is None and not burst_lock_on():
        with _WLock():
            return _tick_body(budget_s, nodes, burst=False)
    return _tick_body(budget_s, nodes, burst=(nodes is None))
def _tick_body(budget_s=840, nodes=None, burst=False):
    ml.DEADLINE[0] = time.time() + budget_s; t_end = time.time() + budget_s - 150; t_end_va1 = time.time() + max(budget_s - 60, budget_s * 0.85)   # GB47: va1_front t0-only runs to -60s
    res = {}
    def _prep():
        qd = jload(Q + "/queue.json", {}); sel = nodes if nodes is not None else select()
        if nodes is None: sel = sel + [k for k, v in qd.items() if v.get("forced") and v.get("status") == "pending" and k not in sel]   # 7.84: explicit requeues (e.g. a program that lost serving)
        if nodes is None and lc4_on():   # lc4 (AUDIT 8.35, ...): censored grid nodes get one lc4 t0 pass (writer counters NOT reset -> no new paid calls)
            for k in sel:
                e = qd.get(k)
                if e and e.get("status") == "censored" and not e.get("lc4_tried") and CUR.N.get(k, {}).get("family") == "grid":
                    e.update(status="pending", why=None, next_try=0); log({"ev": "lc4_requeue", "node": k})
        if nodes is None: sel = SC1.requeue(sys.modules[__name__], qd, sel)   # sc1 (AUDIT SC1): one t0-cs1enum pass, t0-only pass for non-frontier prelib nodes, writer unstarve + blocked-first order
        if nodes is None and e9b_on():   # e9b (AUDIT 8.32, ...): stuck nodes first, by episodes consumed
            q9 = e9b_requeue(qd); sel = q9 + [k for k in sel if k not in q9]
        if nodes is None and aw1_on():   # aw1: censored nodes come back after an adaptive cooldown
            AW1_B[0] = None; AW1_LOG.update(caps={}, cool={}, requeued=[])
            qa = aw1_requeue(qd, sel); sel = qa + [k for k in sel if k not in qa]
        if burst: jsave(Q + "/queue.json", qd)
        return qd, sel
    if burst:
        with _WLock(): qd, sel = _prep()
    else:
        qd, sel = _prep()
    if nodes is None: sel = va1_front(qd, sel, t_end_va1, res)   # GB47/VA1F: staged verified VA1 nodes FIRST (t0-only, $0) before lc4s/sg1/paid; kill wq1/VA1F_OFF
    if nodes is None and lc4_on() and lc4s_on() and time.time() < t_end:   # lc4s (AUDIT 8.43, ...)
        if burst:
            _wq_yield(t_end)
            with _WLock():
                qd = jload(Q + "/queue.json", {})
                r4 = lc4s_pass(qd, min(t_end, time.time() + LC4S_CAP_S)); res.update({k: "lc4s:" + v for k, v in r4.items()})
                jsave(Q + "/queue.json", qd)
        else:
            r4 = lc4s_pass(qd, min(t_end, time.time() + LC4S_CAP_S)); res.update({k: "lc4s:" + v for k, v in r4.items()})
    def _post_prep(qd, sel):
        for n in sel:
            if n not in qd: qd[n] = {"status": "pending", "t_add": now()}
        if nodes is None and sg1_on() and sm2_on():   # RQ1 Reconsolidation Re-queue (AUDIT RQ1 prereg): $0 re-look at tried censored nodes when library/shape order changed; kill wq1/RQ1_OFF
            try: import sm2; sel = sm2.requeue(sys.modules[__name__], qd, sel)
            except Exception: pass
        if nodes is None and sg1_on(): res.update(sg1_sweep(qd, sel, t_end)); jsave(Q + "/queue.json", qd)   # sg1: $0 library reuse/composition before paid calls
        return qd, sel
    if burst:   # GB70 v3: original tick always runs post-prep (sm2 requeue, sg1) even after va1_front ran past t_end
        _wq_yield(t_end)
        with _WLock():
            qd = jload(Q + "/queue.json", {})
            qd, sel = _post_prep(qd, sel)
            jsave(Q + "/queue.json", qd)
    elif not burst:
        qd, sel = _post_prep(qd, sel)
    for n in sel:
        if time.time() > t_end: break
        if burst:
            _wq_yield(t_end)
            if time.time() > t_end: break
            with _WLock():
                if time.time() > t_end: break
                qd = jload(Q + "/queue.json", {})
                if n not in qd: qd[n] = {"status": "pending", "t_add": now()}
                if qd[n]["status"] not in ("pending", "running"): continue
                if qd[n].get("next_try", 0) > time.time(): continue   # 7.80 backoff after a timeout
                res[n] = run_target(qd, n, ["t0"] if qd[n].get("sc1_only") else TIERS); SC1.after(sys.modules[__name__], qd, n, res[n]); jsave(Q + "/queue.json", qd)   # sc1: t0-only targets never reach the paid writer
        else:
            if qd[n]["status"] not in ("pending", "running"): continue
            if qd[n].get("next_try", 0) > time.time(): continue   # 7.80 backoff after a timeout
            res[n] = run_target(qd, n, ["t0"] if qd[n].get("sc1_only") else TIERS); SC1.after(sys.modules[__name__], qd, n, res[n]); jsave(Q + "/queue.json", qd)   # sc1: t0-only targets never reach the paid writer
    if burst:
        with _WLock():
            qd = jload(Q + "/queue.json", {})
            if aw1_on(): aw1_save(qd)
            jsave(Q + "/queue.json", qd)
    else:
        if aw1_on(): aw1_save(qd)
        jsave(Q + "/queue.json", qd)
    log({"ev": "tick", "res": res, "spend_today": round(spend_today(), 4)}); readout(); print(json.dumps(res)); return res
if __name__ == "__main__":
    a = sys.argv[1:] or ["status"]
    if a[0] == "select": print(json.dumps(select(), indent=1))
    elif a[0] == "tick": tick(float(a[1]) if len(a) > 1 else 840)
    elif a[0] == "readout": print(json.dumps(readout(), indent=1))
    elif a[0] == "uncensor":
        qd = jload(Q + "/queue.json", {}); qd.pop(a[1], None); jsave(Q + "/queue.json", qd); print("uncensored", a[1])
    else: print(json.dumps({"on": on(), "spend_today": spend_today(), "cap": CAP, "queue": {k: {kk: v.get(kk) for kk in ("status", "why", "tier")} for k, v in jload(Q + "/queue.json", {}).items()}}, indent=1))
