#!/usr/bin/env python3
"""Deterministic paired & clustered ML evaluation statistics gate.

Computes (zero external dependencies, pure Python stdlib):
  - Exact Clopper-Pearson 95% confidence intervals (binomial tail bisection).
  - Exact two-sided paired McNemar p-values + discordant pair IDs.
  - Cluster-level sign-flip permutation p-values (exact if <=16 non-zero clusters,
    else deterministic seeded Monte Carlo R=20000).
  - Holm-Bonferroni step-down adjusted p-values across all metrics in the run.
  - Deadline-state vs. strict no-timeout pass rates (when --timeout-key is given).
  - Exact list of candidate regressions & failure IDs for verbatim trajectory inspection.

Exits 0 on PASS, 1 if any --veto-drop-pp / --require-p-lt gate is violated.
"""

from __future__ import annotations

import argparse
import collections
import itertools
import json
import math
import pathlib
import random
import sys
from typing import Any


def _load_records(path: pathlib.Path, list_key: str | None) -> list[dict[str, Any]]:
    raw = path.read_bytes().decode("utf-8").strip()
    if not raw:
        return []
    if raw.startswith("{") or raw.startswith("["):
        try:
            obj = json.loads(raw)
            if isinstance(obj, list):
                return obj
            if isinstance(obj, dict):
                if list_key:
                    cur: Any = obj
                    for part in list_key.split("."):
                        cur = cur[part]
                    if not isinstance(cur, list):
                        raise ValueError(f"--list-key {list_key!r} did not resolve to a list")
                    return cur
                for fallback in ("records", "results", "cases", "items"):
                    if isinstance(obj.get(fallback), list):
                        return obj[fallback]
                raise ValueError(f"JSON object in {path} requires --list-key")
        except json.JSONDecodeError:
            pass
    # Strict newline-only JSONL
    out: list[dict[str, Any]] = []
    for line in raw.split("\n"):
        line = line.rstrip("\r").strip()
        if line:
            out.append(json.loads(line))
    return out


def _as_bool01(val: Any) -> int:
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return 1 if val != 0 else 0
    if isinstance(val, str):
        return 1 if val.strip().lower() in ("1", "true", "yes", "pass", "passed") else 0
    return 1 if val else 0


def _binom_tail_upper(k: int, n: int, p: float) -> float:
    """P(Bin(n, p) >= k) computed in log space for numerical stability."""
    if k <= 0:
        return 1.0
    if k > n or p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    log_p = math.log(p)
    log_q = math.log1p(-p)
    log_n_fact = math.lgamma(n + 1)
    total = 0.0
    for i in range(k, n + 1):
        lp = log_n_fact - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q
        total += math.exp(lp)
    return min(1.0, total)


def _binom_tail_lower(k: int, n: int, p: float) -> float:
    """P(Bin(n, p) <= k) computed in log space."""
    if k >= n:
        return 1.0
    if k < 0 or p >= 1.0:
        return 0.0
    if p <= 0.0:
        return 1.0
    log_p = math.log(p)
    log_q = math.log1p(-p)
    log_n_fact = math.lgamma(n + 1)
    total = 0.0
    for i in range(0, k + 1):
        lp = log_n_fact - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q
        total += math.exp(lp)
    return min(1.0, total)


def clopper_pearson_ci(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    half = alpha / 2.0
    if k == 0:
        lo = 0.0
    else:
        a, b = 0.0, 1.0
        for _ in range(60):
            mid = 0.5 * (a + b)
            if _binom_tail_upper(k, n, mid) > half:
                b = mid
            else:
                a = mid
        lo = 0.5 * (a + b)
    if k == n:
        hi = 1.0
    else:
        a, b = 0.0, 1.0
        for _ in range(60):
            mid = 0.5 * (a + b)
            if _binom_tail_lower(k, n, mid) > half:
                a = mid
            else:
                b = mid
        hi = 0.5 * (a + b)
    return (round(lo * 100.0, 2), round(hi * 100.0, 2))


def exact_mcnemar_two_sided(b: int, c: int) -> float:
    m = b + c
    if m == 0:
        return 1.0
    k = min(b, c)
    log_m_fact = math.lgamma(m + 1)
    log_half_m = -m * math.log(2.0)
    tail = 0.0
    for i in range(0, k + 1):
        tail += math.exp(log_m_fact - math.lgamma(i + 1) - math.lgamma(m - i + 1) + log_half_m)
    return min(1.0, 2.0 * tail)


def cluster_sign_flip_p(cluster_diffs: list[float], *, mc_reps: int = 20000, seed: int = 0) -> dict[str, Any]:
    nz = [d for d in cluster_diffs if abs(d) > 1e-12]
    m = len(nz)
    if m == 0:
        return {"p": 1.0, "method": "exact", "n_clusters": len(cluster_diffs), "n_nonzero_clusters": 0}
    obs = abs(sum(nz))
    if m <= 16:
        total = 1 << m
        ge = 0
        for signs in itertools.product((-1.0, 1.0), repeat=m):
            val = abs(sum(s * d for s, d in zip(signs, nz)))
            if val >= obs - 1e-12:
                ge += 1
        return {
            "p": ge / total,
            "method": "exact",
            "n_clusters": len(cluster_diffs),
            "n_nonzero_clusters": m,
        }
    rng = random.Random(seed)
    ge = 0
    for _ in range(mc_reps):
        val = abs(sum((d if rng.getrandbits(1) else -d) for d in nz))
        if val >= obs - 1e-12:
            ge += 1
    return {
        "p": (ge + 1) / (mc_reps + 1),
        "method": f"monte_carlo(R={mc_reps},seed={seed})",
        "n_clusters": len(cluster_diffs),
        "n_nonzero_clusters": m,
    }


def holm_bonferroni(p_values: list[float]) -> list[float]:
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adj = [0.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, p_values[idx] * (m - rank))
        running_max = max(running_max, val)
        adj[idx] = running_max
    return adj


def _detect_id_key(rec: dict[str, Any], requested: str) -> str:
    if requested in rec:
        return requested
    for k in ("id", "task", "case_id", "task_id", "uid"):
        if k in rec:
            return k
    raise KeyError(f"Could not find ID key {requested!r} in record keys={sorted(rec)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic paired & clustered ML evaluation statistics gate.")
    ap.add_argument("--baseline", required=True, help="Baseline per-case JSON/JSONL file.")
    ap.add_argument("--candidate", required=True, help="Candidate per-case JSON/JSONL file.")
    ap.add_argument("--list-key", default="", help="Optional dot-path to list inside both JSON files (e.g. per_task_injected).")
    ap.add_argument("--baseline-list-key", default="", help="Override dot-path for baseline JSON (e.g. no_guard.per_task_clean).")
    ap.add_argument("--candidate-list-key", default="", help="Override dot-path for candidate JSON (e.g. per_task_clean).")
    ap.add_argument("--id-key", default="id", help="Record ID key (auto-detects id/task/case_id if omitted).")
    ap.add_argument("--metric", action="append", required=True, help="Binary 0/1 metric key to compare (repeatable).")
    ap.add_argument("--cluster-key", default="", help="Optional cluster ID key for cluster sign-flip permutation p-value.")
    ap.add_argument("--timeout-key", default="", help="Optional error/timeout key (non-empty = timed out) for SP_dl vs SP_noTO.")
    ap.add_argument("--veto-drop-pp", action="append", default=[], help="Fail gate if metric drops by >pp, format key=max_drop_pp.")
    ap.add_argument("--require-p-lt", action="append", default=[], help="Fail gate if McNemar p >= thresh, format key=p_max.")
    ap.add_argument("--out", default="", help="Optional JSON output path.")
    args = ap.parse_args()

    base_recs = _load_records(pathlib.Path(args.baseline), (args.baseline_list_key or args.list_key) or None)
    cand_recs = _load_records(pathlib.Path(args.candidate), (args.candidate_list_key or args.list_key) or None)
    if not base_recs or not cand_recs:
        print(json.dumps({"passed": False, "error": "empty baseline or candidate records"}, indent=2))
        return 1

    id_k_b = _detect_id_key(base_recs[0], args.id_key)
    id_k_c = _detect_id_key(cand_recs[0], args.id_key)
    base_map = {str(r[id_k_b]): r for r in base_recs}
    cand_map = {str(r[id_k_c]): r for r in cand_recs}
    aligned_ids = sorted(set(base_map) & set(cand_map))
    if not aligned_ids:
        print(json.dumps({"passed": False, "error": "0 aligned IDs between baseline and candidate"}, indent=2))
        return 1

    veto_drops: dict[str, float] = {}
    for spec in args.veto_drop_pp:
        k, v = spec.split("=", 1)
        veto_drops[k] = float(v)
    req_ps: dict[str, float] = {}
    for spec in args.require_p_lt:
        k, v = spec.split("=", 1)
        req_ps[k] = float(v)

    metric_reports: dict[str, Any] = {}
    raw_mcnemar_ps: list[float] = []
    raw_cluster_ps: list[float] = []
    metric_names = list(args.metric)

    for m in metric_names:
        b_vals = {cid: _as_bool01(base_map[cid].get(m, 0)) for cid in aligned_ids}
        c_vals = {cid: _as_bool01(cand_map[cid].get(m, 0)) for cid in aligned_ids}
        n = len(aligned_ids)
        b_sum = sum(b_vals.values())
        c_sum = sum(c_vals.values())
        cand_only = [cid for cid in aligned_ids if c_vals[cid] == 1 and b_vals[cid] == 0]
        base_only = [cid for cid in aligned_ids if c_vals[cid] == 0 and b_vals[cid] == 1]
        cand_fail = [cid for cid in aligned_ids if c_vals[cid] == 0]
        p_mc = exact_mcnemar_two_sided(len(cand_only), len(base_only))
        raw_mcnemar_ps.append(p_mc)

        cluster_info = None
        if args.cluster_key:
            by_cl: dict[str, list[int]] = collections.defaultdict(list)
            for cid in aligned_ids:
                cl = str(cand_map[cid].get(args.cluster_key, base_map[cid].get(args.cluster_key, cid)))
                by_cl[cl].append(c_vals[cid] - b_vals[cid])
            cl_means = [sum(v) / len(v) for v in by_cl.values()]
            cluster_info = cluster_sign_flip_p(cl_means)
            raw_cluster_ps.append(cluster_info["p"])

        timeout_split = None
        if args.timeout_key:
            b_noto = sum(1 for cid in aligned_ids if b_vals[cid] == 1 and not base_map[cid].get(args.timeout_key))
            c_noto = sum(1 for cid in aligned_ids if c_vals[cid] == 1 and not cand_map[cid].get(args.timeout_key))
            c_to_ids = [cid for cid in aligned_ids if cand_map[cid].get(args.timeout_key)]
            timeout_split = {
                "baseline_no_timeout_count": b_noto,
                "baseline_no_timeout_pct": round(b_noto / n * 100.0, 2),
                "candidate_no_timeout_count": c_noto,
                "candidate_no_timeout_pct": round(c_noto / n * 100.0, 2),
                "candidate_timeout_count": len(c_to_ids),
                "candidate_timeout_ids": c_to_ids,
            }

        metric_reports[m] = {
            "n": n,
            "baseline_count": b_sum,
            "baseline_pct": round(b_sum / n * 100.0, 2),
            "baseline_ci95_pct": list(clopper_pearson_ci(b_sum, n)),
            "candidate_count": c_sum,
            "candidate_pct": round(c_sum / n * 100.0, 2),
            "candidate_ci95_pct": list(clopper_pearson_ci(c_sum, n)),
            "delta_pp": round((c_sum - b_sum) / n * 100.0, 2),
            "discordant_cand_only": len(cand_only),
            "discordant_base_only": len(base_only),
            "mcnemar_p": p_mc,
            "cluster_permutation": cluster_info,
            "timeout_accounting": timeout_split,
            "cand_only_ids": cand_only,
            "base_only_ids": base_only,
            "candidate_zero_ids_sample": cand_fail[:25],
        }

    holm_mc = holm_bonferroni(raw_mcnemar_ps)
    holm_cl = holm_bonferroni(raw_cluster_ps) if raw_cluster_ps else []
    for idx, m in enumerate(metric_names):
        metric_reports[m]["mcnemar_holm_p"] = holm_mc[idx]
        if holm_cl and metric_reports[m]["cluster_permutation"]:
            metric_reports[m]["cluster_permutation"]["holm_p"] = holm_cl[idx]

    failures: list[str] = []
    for m, max_drop in veto_drops.items():
        if m not in metric_reports:
            failures.append(f"veto metric {m!r} not computed")
            continue
        delta = metric_reports[m]["delta_pp"]
        if delta < -max_drop:
            failures.append(f"veto_regression:{m} delta={delta:+.2f}pp < -{max_drop:.2f}pp")
    for m, p_lim in req_ps.items():
        if m not in metric_reports:
            failures.append(f"require_p metric {m!r} not computed")
            continue
        p_val = metric_reports[m]["mcnemar_p"]
        if p_val >= p_lim:
            failures.append(f"significance_not_met:{m} mcnemar_p={p_val:.4g} >= {p_lim}")

    report = {
        "passed": len(failures) == 0,
        "failures": failures,
        "aligned_n": len(aligned_ids),
        "baseline_unmatched": len(base_map) - len(aligned_ids),
        "candidate_unmatched": len(cand_map) - len(aligned_ids),
        "metrics": metric_reports,
    }
    text_out = json.dumps(report, indent=2)
    if args.out:
        pathlib.Path(args.out).write_text(text_out + "\n", encoding="utf-8")
    print(text_out)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
