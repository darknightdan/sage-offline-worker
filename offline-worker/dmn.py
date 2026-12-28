#!/usr/bin/env python3
"""Default Mode Network (DMN) idle-time maintenance for Sage / the Little Logic Model.

Approved by Dan Miller on 2026-12-28.

Stdlib only. Read-only. DMN never mutates live served programs: it only writes offline
JSON reports of (a) adversarial stress-test findings and (b) shorter / more general
replacement candidates. Anything it finds still has to pass SageFree's normal
zero-wrong admission gates before it can change what is served.

Modes
  stress    Hammer every served program with fresh + shifted generated tasks
            (default 500 fresh + 500 shifted = 1000) and report wrong answers,
            abstains and crashes. Tasks come only from the seeded generators
            (CUR.gen_node / shift generators); stored panels are never read.
  compress  For every served program, search strictly shorter chains (proper
            subsequences of its own chain + every library chain up to length 3)
            and strictly more general variants (same chain, parameter inferred
            over the full parameter range). A candidate survives the screen only
            if it gives 0 wrong answers and never changes an answer the served
            program gives. Survivors then go through the unchanged 4 zero-wrong
            gates (gate, shift_check, sc1.xcheck + lc5, 300 fresh). Exact byte
            savings (source bytes and bytecode bytes) are measured.

Held-out safety: served programs whose node is flagged held-out are dropped at load.
Only nodes that have a served program are ever generated.

usage:
  python3 dmn.py --snapshot served.json --mode stress|compress|both --out DIR
                 [--shard I --shards N] [--workers W] [--fresh 500] [--shift 500]
"""
import argparse
import ast
import hashlib
import itertools
import json
import marshal
import os
import random
import re
import sys
import time
import zlib

DMN_VERSION = "dmn-2"
NOTE = ("Offline DMN maintenance report only. DMN never mutates live served programs; "
        "SageFree decides any change through its normal zero-wrong gates.")

DOM_OPS = {
    "grid": ["g_fv", "g_fh", "g_T", "g_rot1", "g_gL", "g_gD", "g_bord", "g_inv"],
    "list": ["l_sort", "l_rev", "l_cum", "l_rotk", "l_dedupe", "l_even", "l_double", "l_addk"],
    "nlist": ["q_diff", "q_addidx", "q_mod7", "q_mulk", "q_pmax", "q_neg", "q_odd", "q_sqm"],
    "str": ["s_rev", "s_sortw", "s_caesar", "s_revw", "s_dedup", "s_upper", "s_rotw", "s_vow"],
    "arith": ["a_add3", "a_add7", "a_sub4", "a_mul2", "a_mul3", "a_add11", "a_sds", "a_dsum"],
}
EXHAUSTIVE_MAX_LEN = 3      # every library chain of length 1..3 in the program's domain
MAX_GATE_CANDIDATES = 4     # full 4-gate checks per program (shortest / most promising first)
SCREEN_FRESH = 40
SCREEN_SHIFT = 40
CONFIRM_FRESH = 150
CONFIRM_SHIFT = 150


# ---------------------------------------------------------------- helpers
def canon(o):
    return json.dumps(o, sort_keys=True)


def sizes(src):
    """(source bytes, bytecode bytes including nested code objects)."""
    total = [0]

    def walk(co):
        total[0] += len(co.co_code)
        for c in co.co_consts:
            if hasattr(c, "co_code"):
                walk(c)
    try:
        walk(compile(src, "<dmn>", "exec"))
    except Exception:
        return len(src.encode("utf-8")), None
    return len(src.encode("utf-8")), total[0]


def parse_chain(src):
    """Return (chain, domain) for an sc1 cs1enum chain program, else (None, None)."""
    m = re.search(r"cs1enum program: chain (\[.*?\]) \(domain (\w+)\)", src or "")
    if not m:
        return None, None
    try:
        ch = ast.literal_eval(m.group(1))
    except Exception:
        ch = re.findall(r"[a-z]+_[A-Za-z0-9]+", m.group(1).replace("\\", ""))
    if not isinstance(ch, list) or not ch:
        return None, None
    return [str(x) for x in ch], m.group(2)


def domain_of(prog):
    ch, dom = parse_chain(prog.get("src", ""))
    if dom in DOM_OPS:
        return dom
    spec = prog.get("spec") or {}
    if spec.get("domain") in DOM_OPS:
        return spec["domain"]
    fam = prog.get("node", "").split(":")[0]
    return {"seq": "arith"}.get(fam, fam if fam in DOM_OPS else None)


def load_served(path):
    """Load the served snapshot and drop held-out nodes. Returns (programs, dropped_heldout)."""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    progs = raw["programs"] if isinstance(raw, dict) else raw
    keep, dropped = [], 0
    for p in progs:
        spec = p.get("spec") or {}
        if p.get("heldout") or p.get("holdout") or spec.get("heldout") or spec.get("holdout"):
            dropped += 1
            continue
        keep.append(p)
    keep.sort(key=lambda p: p["node"])
    return keep, dropped


def shard_slice(items, shard, shards):
    return [x for i, x in enumerate(items) if i % shards == shard]


def _seed_rng(node, salt, tag):
    return random.Random((salt << 20) ^ zlib.crc32((node + "|" + tag).encode()) ^ 0x0D3F)


# ---------------------------------------------------------------- backends
class SageBackend:
    """Uses the Sage snapshot mounted at /root/.sage (same code paths as the offline 4-gate checks)."""

    def __init__(self, sage_dir="/root/.sage", programs=()):
        self.S = sage_dir
        for p in (sage_dir, sage_dir + "/tools", sage_dir + "/claude/work/exp5445"):
            if p not in sys.path:
                sys.path.insert(0, p)
        import microloop as ML, wq1 as W, sc1 as SC1, cs1enum as CE, curriculum as CUR, sp1
        self.ML, self.W, self.SC1, self.CE, self.CUR, self.sp1 = ML, W, SC1, CE, CUR, sp1
        import seqshift
        self.SS = seqshift
        self.injected = []
        for p in programs:
            n, spec = p["node"], p.get("spec")
            if spec and n not in CUR.N and not spec.get("heldout"):
                CUR.N[n] = CUR.CS1.cur_node(spec)
                self.injected.append(n)

    def known(self, node):
        return node in self.CUR.N

    def gen(self, node, count, salt, shifted):
        CUR, ML = self.CUR, self.ML
        nd = CUR.N[node]
        out = []
        if shifted and node in self.SS.NODES:
            try:
                return list(self.SS.tasks(node, count, salt))
            except Exception:
                return []
        d = None
        if shifted:
            if nd.get("kind") == "ext1":
                d = "ext"
            else:
                rd = nd.get("ref_d") or 1
                for cand in (rd + 1, rd + 2, rd - 1):
                    if cand >= 1:
                        try:
                            if CUR.gen_node(ML, node, 12345, cand)[0] is not None:
                                d = cand
                                break
                        except Exception:
                            pass
                if d is None:
                    return []
        r = _seed_rng(node, salt, "shift" if shifted else "fresh")
        tries = 0
        while len(out) < count and tries < count * 20:
            tries += 1
            s = r.getrandbits(48)
            try:
                if d == "ext":
                    sys.path.insert(0, os.path.join(CUR.HERE, "ext1"))
                    import ext as EXTG
                    t = EXTG.gen(nd, s, True)
                else:
                    t = CUR.gen_node(ML, node, s, d)[0]
            except Exception:
                t = None
            if t is not None:
                out.append(t)
        return out

    def run_checked(self, src, tasks):
        """Like run, but returns (outs, err). outs is None when the whole sandbox batch failed
        (timeout / no output / crash), so callers can tell a batch failure from real abstains."""
        if not tasks:
            return [], None
        out, err = self.sp1.run_prog(src, tasks)
        if out is None:
            return None, (err or "batch failed")
        if len(out) != len(tasks):
            return None, "short output %d/%d" % (len(out), len(tasks))
        res = []
        for t, a in zip(tasks, out):
            try:
                res.append(self.sp1.norm(a, t["family"]))
            except Exception:
                res.append(a)
        return res, None

    def run(self, src, tasks):
        out, err = self.run_checked(src, tasks)
        if out is None:
            return [None] * len(tasks)
        return out

    def live_checked(self, src, tasks):
        """Live cb1 filter for one program (same logic as review/verify3.py): the program is run on
        cb1.probes(t) (leave-one-out over the task's own visible pairs) + [t], and cb1.fit_answer decides
        whether it may answer. Returns (answers, err); an answer is None when the live filter abstains."""
        if not tasks:
            return [], None
        import cb1
        spans = []
        flat = []
        for t in tasks:
            pr = cb1.probes(t)
            spans.append(pr)
            flat += list(pr) + [t]
        out, err = self.sp1.run_prog(src, flat)
        if out is None:
            return None, (err or "batch failed")
        if len(out) != len(flat):
            return None, "short output %d/%d" % (len(out), len(flat))
        res = []
        k = 0
        for t, pr in zip(tasks, spans):
            seg = out[k:k + len(pr) + 1]
            k += len(pr) + 1
            try:
                res.append(cb1.fit_answer(self.ML, t, pr, seg))
            except Exception:
                res.append(None)
        return res, None

    def program_src(self, dom, chain):
        return self.CE.program_src(dom, list(chain))

    def general_src(self, dom, chain):
        """Same chain, but the inferred parameter may take any value in its full range."""
        src = self.CE.program_src(dom, list(chain))
        m = re.search(r"^PS = (.*)$", src, re.M)
        if not m:
            return None
        try:
            ps = ast.literal_eval(m.group(1))
        except Exception:
            return None
        full = list(range(0, 10)) if dom == "grid" else list(range(0, 27))
        if set(full) <= set(ps) or ps == [None]:
            return None
        return src[:m.start()] + "PS = %r" % full + src[m.end():]

    def gates(self, node, src):
        W, SC1, CUR, ML = self.W, self.SC1, self.CUR, self.ML
        r = {}
        g_ok, _ = W.gate(node, src); r["gate_ok"] = bool(g_ok)
        if not g_ok:
            r["res"] = "gate fail"; return r
        s_ok, _ = W.shift_check(node, src); r["shift_ok"] = bool(s_ok)
        if not s_ok:
            r["res"] = "shift fail"; return r
        x = SC1.xcheck(W, src, node)
        r["xcheck"] = {k: x.get(k) for k in ("ok", "fits", "wrong", "tasks", "why")}
        if "lc5" in x:
            r["xcheck"]["lc5"] = {k: x["lc5"].get(k) for k in ("ok", "fits", "wrong", "tasks", "why")}
        if not x.get("ok"):
            r["res"] = "cross-type false fit"; return r
        rr = random.Random(101 + sum(map(ord, node))); v = a = w = 0
        outs_tasks = []
        for _ in range(1500):
            if v >= 300:
                break
            try:
                t = CUR.gen_node(ML, node, rr.getrandbits(48), None)[0]
            except Exception:
                t = None
            if t:
                outs_tasks.append(t); v += 1
        for t, o in zip(outs_tasks, self.run(src, outs_tasks)):
            if o is None:
                continue
            a += 1; w += canon(o) != canon(t["answer"])
        r["fresh"] = [a, w]; r["fresh_valid"] = v
        xw = r["xcheck"].get("wrong")
        lw = (r["xcheck"].get("lc5") or {}).get("wrong")
        ok = (w == 0 and v >= 200 and a >= 200 and a >= 0.67 * v and xw in (0, None) and lw in (0, None))
        r["res"] = "PASS" if ok else "fresh wrong/refuse"
        return r


# ---------------------------------------------------------------- scoring
def score(tasks, outs):
    answered = wrong = 0
    for t, o in zip(tasks, outs):
        if o is None:
            continue
        answered += 1
        wrong += canon(o) != canon(t["answer"])
    return {"tasks": len(tasks), "answered": answered, "abstained": len(tasks) - answered, "wrong": wrong}


RETRY_CHUNK = 25           # a failed sandbox batch is retried in chunks of this size ...
RETRY_CHUNK2 = 5           # ... then this size ...
LIVE_CHUNK = 25            # live-filter tasks per sandbox batch (each task adds its leave-one-out probes)


def _checked(be, name, src, tasks):
    """Call be.<name>_checked when available; fall back to be.run (never reports a batch failure)."""
    fn = getattr(be, name + "_checked", None)
    if fn is not None:
        return fn(src, tasks)
    return be.run(src, tasks), None


def run_resilient(be, src, tasks, name="run", chunk=RETRY_CHUNK, first=None):
    """Run src on tasks. If the sandbox batch fails, retry in smaller chunks (chunk, RETRY_CHUNK2, 1).
    Returns (outs, failed_mask, info). failed_mask[i] is True only when even a single-task run failed;
    those tasks are batch failures, NOT abstains."""
    n = len(tasks)
    outs = [None] * n
    failed = [False] * n
    info = {"batch_fail_events": 0, "retried_tasks": 0, "errors": []}
    if not n:
        return outs, failed, info

    ladder = [c for c in (chunk, RETRY_CHUNK2, 1) if c >= 1]

    def go(idx, level):
        """level -1 = the whole batch; otherwise ladder[level] is the chunk size used for idx."""
        sub = [tasks[i] for i in idx]
        o, err = _checked(be, name, src, sub)
        if o is not None and len(o) == len(sub):
            for i, a in zip(idx, o):
                outs[i] = a
            return
        info["batch_fail_events"] += 1
        if len(info["errors"]) < 5:
            info["errors"].append({"tasks": len(sub), "err": str(err)[:160]})
        if len(idx) == 1:
            failed[idx[0]] = True
            return
        nl = level + 1
        while nl < len(ladder) - 1 and ladder[nl] >= len(idx):
            nl += 1          # skip a retry size that would not split this piece
        if nl >= len(ladder):
            for i in idx:
                failed[i] = True
            return
        nxt = ladder[nl]
        if level == -1:
            info["retried_tasks"] += len(idx)
        for j in range(0, len(idx), nxt):
            go(idx[j:j + nxt], nl)

    if first and n > first:
        # start in chunks (used by the live filter, whose batches carry every task's probes)
        lvl = ladder.index(first) if first in ladder else 0
        for j in range(0, n, first):
            go(list(range(j, min(n, j + first))), lvl)
    else:
        go(list(range(n)), -1)
    return outs, failed, info


def score_masked(tasks, outs, failed):
    answered = wrong = bf = 0
    for t, o, f in zip(tasks, outs, failed):
        if f:
            bf += 1
            continue
        if o is None:
            continue
        answered += 1
        wrong += canon(o) != canon(t["answer"])
    scored = len(tasks) - bf
    return {"tasks": len(tasks), "answered": answered, "abstained": scored - answered, "wrong": wrong, "batch_fail": bf}


def stress_program(prog, be, n_fresh=500, n_shift=500, salt=20261228, live=True):
    n = prog["node"]
    rec = {"node": n, "hash": prog.get("hash"), "srcs": prog.get("srcs"), "mode": "stress"}
    if not be.known(n):
        rec["status"] = "no generator"; return rec
    fresh = be.gen(n, n_fresh, salt, False)
    shift = be.gen(n, n_shift, salt + 1, True)
    fo, ff, fi = run_resilient(be, prog["src"], fresh, "run")
    so, sf, si = run_resilient(be, prog["src"], shift, "run")
    rec["fresh"] = score_masked(fresh, fo, ff)
    rec["shift"] = score_masked(shift, so, sf)
    rec["seeds_total"] = len(fresh) + len(shift)
    wrong = rec["fresh"]["wrong"] + rec["shift"]["wrong"]
    rec["wrong_total"] = wrong
    rec["raw_wrong"] = wrong
    batch_fail = rec["fresh"]["batch_fail"] + rec["shift"]["batch_fail"]
    rec["batch_fail"] = batch_fail
    ev = fi["batch_fail_events"] + si["batch_fail_events"]
    rec["batch_fail_events"] = ev
    if ev:
        rec["batch_errors"] = (fi["errors"] + si["errors"])[:5]
    flags = []
    if wrong:
        flags.append("WRONG")
    live_wrong = None
    if live and hasattr(be, "live_checked"):
        lf, lff, lfi = run_resilient(be, prog["src"], fresh, "live", chunk=LIVE_CHUNK, first=LIVE_CHUNK)
        ls, lsf, lsi = run_resilient(be, prog["src"], shift, "live", chunk=LIVE_CHUNK, first=LIVE_CHUNK)
        live_wrong = 0
        lex = []
        live_stats = {}
        for kind, ts, lo, lm in (("fresh", fresh, lf, lff), ("shift", shift, ls, lsf)):
            st = {"answered": 0, "abstained": 0, "wrong": 0, "batch_fail": 0}
            for t, o, f in zip(ts, lo, lm):
                if f:
                    st["batch_fail"] += 1
                elif o is None:
                    st["abstained"] += 1
                elif canon(o) == canon(t["answer"]):
                    st["answered"] += 1
                else:
                    st["answered"] += 1
                    st["wrong"] += 1
                    live_wrong += 1
                    if len(lex) < 3:
                        lex.append({"kind": kind, "seed": t.get("seed"), "got": o, "answer": t["answer"]})
            live_stats[kind] = st
        rec["live"] = live_stats
        rec["live_wrong"] = live_wrong
        rec["live_batch_fail"] = sum(live_stats[k]["batch_fail"] for k in live_stats)
        lev = lfi["batch_fail_events"] + lsi["batch_fail_events"]
        if lev:
            rec["live_batch_fail_events"] = lev
        # raw wrong answers that the live filter blocks (abstains or answers differently-but-correctly)
        blocked = 0
        for ts, ro, rf, lo, lm in ((fresh, fo, ff, lf, lff), (shift, so, sf, ls, lsf)):
            for t, r_, rfm, l_, lfm in zip(ts, ro, rf, lo, lm):
                if rfm or r_ is None or canon(r_) == canon(t["answer"]):
                    continue
                if lfm or l_ is None or canon(l_) == canon(t["answer"]):
                    blocked += 1
        rec["raw_wrong_blocked_live"] = blocked
        if lex:
            rec["live_wrong_examples"] = lex
        if live_wrong:
            flags.append("LIVE_WRONG")
    if rec["seeds_total"] < 0.5 * (n_fresh + n_shift):
        flags.append("SHORT_GENERATION")
    ab = rec["fresh"]["abstained"] + rec["shift"]["abstained"]
    if rec["seeds_total"] and ab > 0.33 * rec["seeds_total"]:
        flags.append("HIGH_ABSTAIN")
    if batch_fail or rec.get("live_batch_fail"):
        flags.append("BATCH_FAIL")
    rec["flags"] = flags
    if live_wrong:
        rec["status"] = "FAIL_LIVE_WRONG"
    elif wrong:
        rec["status"] = "FAIL_WRONG"
    else:
        rec["status"] = "FLAG" if flags else "OK"
    if wrong:
        ex = []
        for kind, ts, os_, fm in (("fresh", fresh, fo, ff), ("shift", shift, so, sf)):
            for t, o, f in zip(ts, os_, fm):
                if not f and o is not None and canon(o) != canon(t["answer"]) and len(ex) < 3:
                    ex.append({"kind": kind, "seed": t.get("seed"), "got": o, "answer": t["answer"]})
        rec["wrong_examples"] = ex
    return rec


def _compare(tasks, served, cand):
    """Screen comparison. Returns dict with wrong, changed (cand differs from a served answer), extra (cand answers where served abstains)."""
    wrong = changed = extra = answered = lost = 0
    for t, s, c in zip(tasks, served, cand):
        if c is None:
            if s is not None:
                lost += 1          # candidate abstains where the served program answers: less general
            continue
        answered += 1
        if canon(c) != canon(t["answer"]):
            wrong += 1
        if s is None:
            extra += 1
        elif canon(s) != canon(c):
            changed += 1
    return {"answered": answered, "wrong": wrong, "changed": changed, "extra": extra, "lost": lost}


def candidate_chains(chain, dom):
    """(chain, kind) candidates: proper subsequences of the served chain, plus every library chain of length 1..3."""
    ops = DOM_OPS.get(dom) or []
    seen = set()
    out = []
    if chain:
        L = len(chain)
        if L <= 12:
            idx_sets = itertools.chain.from_iterable(itertools.combinations(range(L), k) for k in range(1, L))
        else:
            idx_sets = itertools.chain.from_iterable(itertools.combinations(range(L), k) for k in (L - 1, L - 2, L - 3))
        for idx in idx_sets:
            c = tuple(chain[i] for i in idx)
            if c not in seen and all(o in ops for o in c):
                seen.add(c); out.append((list(c), "subsequence"))
    base_len = len(chain) if chain else EXHAUSTIVE_MAX_LEN + 1
    for k in range(1, EXHAUSTIVE_MAX_LEN + 1):
        if chain and k >= base_len:
            break
        for c in itertools.product(ops, repeat=k):
            if c not in seen:
                seen.add(c); out.append((list(c), "exhaustive"))
    return out


def compress_program(prog, be, salt=20261228, gate_candidates=MAX_GATE_CANDIDATES, do_gates=True):
    n = prog["node"]
    src = prog["src"]
    chain, cdom = parse_chain(src)
    dom = domain_of(prog)
    sb, bb = sizes(src)
    rec = {"node": n, "hash": prog.get("hash"), "mode": "compress", "domain": dom,
           "served_chain": chain, "served_ops": len(chain) if chain else None,
           "served_src_bytes": sb, "served_bytecode_bytes": bb}
    if not be.known(n):
        rec["status"] = "no generator"; return rec
    if dom is None:
        rec["status"] = "unknown domain"; return rec
    fresh = be.gen(n, SCREEN_FRESH + CONFIRM_FRESH, salt + 2, False)
    shift = be.gen(n, SCREEN_SHIFT + CONFIRM_SHIFT, salt + 3, True)
    tasks = fresh + shift
    if not tasks:
        rec["status"] = "no generator"; return rec
    served = be.run(src, tasks)
    scr_n = min(SCREEN_FRESH, len(fresh)) + min(SCREEN_SHIFT, len(shift))
    scr_idx = list(range(min(SCREEN_FRESH, len(fresh)))) + list(range(len(fresh), len(fresh) + min(SCREEN_SHIFT, len(shift))))
    scr_tasks = [tasks[i] for i in scr_idx]
    scr_served = [served[i] for i in scr_idx]

    cands = []
    for c, kind in candidate_chains(chain, dom):
        cands.append({"chain": c, "kind": kind, "src": be.program_src(dom, c)})
    if chain and hasattr(be, "general_src"):
        g = be.general_src(dom, chain)
        if g:
            cands.append({"chain": list(chain), "kind": "generalized_params", "src": g})
    # drop the identical source
    cands = [c for c in cands if c["src"] != src]
    rec["candidates_screened"] = len(cands)
    rec["screen_tasks"] = scr_n

    survivors = []
    for c in cands:
        outs = be.run(c["src"], scr_tasks)
        cmp_ = _compare(scr_tasks, scr_served, outs)
        if cmp_["wrong"] or cmp_["changed"] or cmp_["lost"] or cmp_["answered"] == 0:
            continue
        cb, cbc = sizes(c["src"])
        shorter_ops = bool(chain) and len(c["chain"]) < len(chain)
        smaller = cb < sb
        more_general = cmp_["extra"] > 0
        if not (smaller or more_general):
            continue
        c.update({"cmp_screen": cmp_, "cand_src_bytes": cb, "cand_bytecode_bytes": cbc,
                  "shorter_ops": shorter_ops, "smaller_src": smaller})
        survivors.append(c)
    rec["screen_survivors"] = len(survivors)
    if not survivors:
        rec["status"] = "no_candidate"; rec["accepted"] = []; rec["potential_src_bytes_saved"] = 0
        return rec

    # confirm survivors on the larger sample
    confirmed = []
    for c in survivors:
        outs = be.run(c["src"], tasks)
        cmp_ = _compare(tasks, served, outs)
        if cmp_["wrong"] or cmp_["changed"] or cmp_["lost"] or cmp_["answered"] == 0:
            continue
        c["cmp_confirm"] = cmp_
        c["more_general"] = cmp_["extra"] > 0
        if not (c["smaller_src"] or c["more_general"]):
            continue
        confirmed.append(c)
    confirmed.sort(key=lambda c: (c["cand_src_bytes"], len(c["chain"])))
    rec["confirmed_survivors"] = len(confirmed)

    accepted, checked = [], []
    for c in confirmed[:gate_candidates] if do_gates else []:
        t0 = time.time()
        try:
            g = be.gates(n, c["src"])
        except Exception as e:
            g = {"res": "error", "err": repr(e)[:200]}
        row = {"chain": c["chain"], "kind": c["kind"], "cand_ops": len(c["chain"]),
               "cand_src_bytes": c["cand_src_bytes"], "cand_bytecode_bytes": c["cand_bytecode_bytes"],
               "src_bytes_saved": sb - c["cand_src_bytes"],
               "bytecode_bytes_saved": (bb - c["cand_bytecode_bytes"]) if (bb is not None and c["cand_bytecode_bytes"] is not None) else None,
               "more_general": c["more_general"], "extra_answered": c["cmp_confirm"]["extra"],
               "confirm": c["cmp_confirm"], "gates": g, "gate_secs": round(time.time() - t0, 1),
               "cand_src": c["src"]}
        row["zero_wrong_pass"] = bool(g.get("res") == "PASS" and (g.get("fresh") or [0, 1])[1] == 0
                                      and (g.get("xcheck") or {}).get("wrong") in (0, None))
        checked.append(row)
        if row["zero_wrong_pass"]:
            accepted.append(row)
    rec["gated"] = checked
    rec["accepted"] = [{k: v for k, v in a.items()} for a in accepted]
    best = min(accepted, key=lambda a: a["cand_src_bytes"]) if accepted else None
    rec["best"] = best
    rec["potential_src_bytes_saved"] = max(0, best["src_bytes_saved"]) if best else 0
    rec["potential_bytecode_bytes_saved"] = max(0, best["bytecode_bytes_saved"] or 0) if best else 0
    rec["status"] = "replacement_found" if accepted else ("candidate_failed_gates" if checked else "no_candidate")
    return rec



_CTX = None


def _one(p):
    be, mode, n_fresh, n_shift = _CTX
    r = {"node": p["node"]}
    t1 = time.time()
    if mode in ("stress", "both"):
        try:
            r["stress"] = stress_program(p, be, n_fresh, n_shift)
        except Exception as e:
            r["stress"] = {"node": p["node"], "status": "error", "error": repr(e)[:300]}
    if mode in ("compress", "both"):
        try:
            r["compress"] = compress_program(p, be)
        except Exception as e:
            r["compress"] = {"node": p["node"], "status": "error", "error": repr(e)[:300]}
    r["secs"] = round(time.time() - t1, 1)
    return r


# ---------------------------------------------------------------- driver
def run(snapshot, mode, out_dir, shard=0, shards=1, workers=1, n_fresh=500, n_shift=500, backend=None, limit=None):
    os.makedirs(out_dir, exist_ok=True)
    progs, dropped = load_served(snapshot)
    mine = shard_slice(progs, shard, shards)
    if limit:
        mine = mine[:limit]
    be = backend or SageBackend(os.environ.get("SAGE_DIR", "/root/.sage"), progs)
    t0 = time.time()
    results = []

    global _CTX
    _CTX = (be, mode, n_fresh, n_shift)

    if workers > 1 and len(mine) > 1:
        import multiprocessing as mp
        with mp.get_context("fork").Pool(workers) as pool:
            for r in pool.imap(_one, mine, chunksize=1):
                results.append(r)
                print("DONE", r["node"], r["secs"], (r.get("stress") or {}).get("status"), (r.get("compress") or {}).get("status"), flush=True)
    else:
        for p in mine:
            r = _one(p)
            results.append(r)
            print("DONE", r["node"], r["secs"], (r.get("stress") or {}).get("status"), (r.get("compress") or {}).get("status"), flush=True)

    summary = summarize(results, mode)
    summary.update({"dmn_version": DMN_VERSION, "shard": shard, "shards": shards, "mode": mode,
                    "workers": workers, "served_total": len(progs), "heldout_dropped": dropped,
                    "programs_in_shard": len(mine), "fresh_per_program": n_fresh, "shift_per_program": n_shift,
                    "wall_secs": round(time.time() - t0, 1), "note": NOTE,
                    "snapshot_sha256": hashlib.sha256(open(snapshot, "rb").read()).hexdigest()})
    summary["results"] = results
    with open(os.path.join(out_dir, "shard-%d-summary.json" % shard), "w") as f:
        json.dump(summary, f, indent=1)
    return summary


def summarize(results, mode):
    s = {"programs": len(results)}
    if mode in ("stress", "both"):
        st = [r.get("stress") or {} for r in results]
        s["stress"] = {
            "ok": sum(1 for x in st if x.get("status") == "OK"),
            "fail_wrong": sum(1 for x in st if x.get("status") == "FAIL_WRONG"),
            "flagged": sum(1 for x in st if x.get("status") == "FLAG"),
            "errors": sum(1 for x in st if x.get("status") in ("error", "no generator")),
            "seeds_total": sum(x.get("seeds_total") or 0 for x in st),
            "wrong_total": sum(x.get("wrong_total") or 0 for x in st),
            "wrong_nodes": [x.get("node") for x in st if x.get("status") == "FAIL_WRONG"],
            "raw_wrong": sum(x.get("raw_wrong") or 0 for x in st),
            "live_checked": sum(1 for x in st if "live_wrong" in x),
            "live_wrong": sum(x.get("live_wrong") or 0 for x in st),
            "live_wrong_nodes": [x.get("node") for x in st if x.get("live_wrong")],
            "raw_wrong_blocked_live": sum(x.get("raw_wrong_blocked_live") or 0 for x in st),
            "fail_live_wrong": sum(1 for x in st if x.get("status") == "FAIL_LIVE_WRONG"),
            "batch_fail": sum(x.get("batch_fail") or 0 for x in st),
            "batch_fail_events": sum(x.get("batch_fail_events") or 0 for x in st),
            "batch_fail_nodes": [x.get("node") for x in st if x.get("batch_fail") or x.get("live_batch_fail")],
            "live_batch_fail": sum(x.get("live_batch_fail") or 0 for x in st),
            "abstained_total": sum(((x.get("fresh") or {}).get("abstained") or 0) + ((x.get("shift") or {}).get("abstained") or 0) for x in st),
        }
    if mode in ("compress", "both"):
        cp = [r.get("compress") or {} for r in results]
        s["compress"] = {
            "replacement_found": sum(1 for x in cp if x.get("status") == "replacement_found"),
            "candidate_failed_gates": sum(1 for x in cp if x.get("status") == "candidate_failed_gates"),
            "no_candidate": sum(1 for x in cp if x.get("status") == "no_candidate"),
            "errors": sum(1 for x in cp if x.get("status") in ("error", "no generator", "unknown domain")),
            "candidates_screened": sum(x.get("candidates_screened") or 0 for x in cp),
            "potential_src_bytes_saved": sum(x.get("potential_src_bytes_saved") or 0 for x in cp),
            "potential_bytecode_bytes_saved": sum(x.get("potential_bytecode_bytes_saved") or 0 for x in cp),
            "served_src_bytes": sum(x.get("served_src_bytes") or 0 for x in cp),
        }
    s["errors"] = sum(1 for r in results for m in ("stress", "compress") if (r.get(m) or {}).get("status") == "error")
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--mode", default="both", choices=["stress", "compress", "both"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--fresh", type=int, default=500)
    ap.add_argument("--shift", type=int, default=500)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    w = a.workers or os.cpu_count() or 1
    s = run(a.snapshot, a.mode, a.out, a.shard, a.shards, w, a.fresh, a.shift, limit=a.limit or None)
    print(json.dumps({k: v for k, v in s.items() if k != "results"}))


if __name__ == "__main__":
    main()
