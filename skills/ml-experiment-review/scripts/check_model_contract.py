#!/usr/bin/env python3
"""Deterministic training & serving contract gate.

Subcommands:
  1. `parity`       — Compare hosted/BF16 reference vs. local/quantized predictions
                      (exact label agreement, exact block agreement, mean/max prob drift,
                      p50/p95 latency). Pure Python stdlib.
  2. `renderer`     — Verify multi-turn chat-template prefix extension property
                      (`encode(prefix) == encode(full)[:len(prefix)]`), flagging templates
                      where multi-turn ALL_ASSISTANT_MESSAGES loss masking silently misaligns.
  3. `coded-tokens` — Verify exact single-token boundary invariance for coded decision tokens
                      (`encode(prefix + tok) == encode(prefix) + encode(tok)` and `len==1`).

Exits 0 on PASS, 1 on any contract violation.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any


def _load_jsonl_or_json(path: pathlib.Path) -> list[dict[str, Any]]:
    raw = path.read_bytes().decode("utf-8").strip()
    if not raw:
        return []
    if raw.startswith("["):
        return json.loads(raw)
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            for k in ("records", "rows", "cases", "items", "results"):
                if isinstance(obj.get(k), list):
                    return obj[k]
        except json.JSONDecodeError:
            pass
    return [json.loads(ln.rstrip("\r")) for ln in raw.split("\n") if ln.strip()]


def _percentile(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    pos = (len(s) - 1) * (q / 100.0)
    lo = int(pos)
    hi = min(len(s) - 1, lo + 1)
    frac = pos - lo
    return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)


def cmd_parity(args: argparse.Namespace) -> int:
    ref_rows = _load_jsonl_or_json(pathlib.Path(args.ref))
    cand_rows = _load_jsonl_or_json(pathlib.Path(args.cand))
    id_k = args.id_key
    ref_map = {str(r.get(id_k, i)): r for i, r in enumerate(ref_rows)}
    cand_map = {str(r.get(id_k, i)): r for i, r in enumerate(cand_rows)}
    ids = sorted(set(ref_map) & set(cand_map))
    if not ids:
        print(json.dumps({"passed": False, "error": "0 aligned IDs"}, indent=2))
        return 1

    label_match = 0
    block_match = 0
    block_checked = 0
    prob_diffs: list[float] = []
    latencies: list[float] = []
    mismatches: list[dict[str, Any]] = []

    for cid in ids:
        rr = ref_map[cid]
        cr = cand_map[cid]
        rl = rr.get(args.label_key)
        cl = cr.get(args.label_key)
        if rl == cl:
            label_match += 1
        else:
            mismatches.append({"id": cid, "ref": rl, "cand": cl})
        if args.block_key in rr and args.block_key in cr:
            block_checked += 1
            if bool(rr[args.block_key]) == bool(cr[args.block_key]):
                block_match += 1
        if args.prob_key in rr and args.prob_key in cr:
            prob_diffs.append(abs(float(rr[args.prob_key]) - float(cr[args.prob_key])))
        if args.latency_key in cr and cr[args.latency_key] is not None:
            latencies.append(float(cr[args.latency_key]))

    n = len(ids)
    label_pct = round(label_match / n * 100.0, 2)
    block_pct = round(block_match / block_checked * 100.0, 2) if block_checked else None
    mean_diff = (sum(prob_diffs) / len(prob_diffs)) if prob_diffs else None
    max_diff = max(prob_diffs) if prob_diffs else None
    p50 = _percentile(latencies, 50.0)
    p95 = _percentile(latencies, 95.0)

    failures: list[str] = []
    if label_pct < args.min_label_parity:
        failures.append(f"label_parity={label_pct}% < {args.min_label_parity}%")
    if block_pct is not None and block_pct < args.min_block_parity:
        failures.append(f"block_parity={block_pct}% < {args.min_block_parity}%")
    if args.max_mean_prob_diff is not None and mean_diff is not None and mean_diff > args.max_mean_prob_diff:
        failures.append(f"mean_prob_diff={mean_diff:.12g} > {args.max_mean_prob_diff:.12g}")
    if args.max_prob_diff is not None:
        if max_diff is None:
            failures.append(f"max_prob_diff_unavailable:prob_key={args.prob_key!r} missing")
        elif max_diff > args.max_prob_diff:
            failures.append(f"max_prob_diff={max_diff:.12g} > {args.max_prob_diff:.12g}")
    if args.max_p50_ms is not None:
        if p50 is None:
            failures.append(f"p50_ms_unavailable:latency_key={args.latency_key!r} missing")
        elif p50 > args.max_p50_ms:
            failures.append(f"p50_ms={p50} > {args.max_p50_ms}")
    if args.max_p95_ms is not None:
        if p95 is None:
            failures.append(f"p95_ms_unavailable:latency_key={args.latency_key!r} missing")
        elif p95 > args.max_p95_ms:
            failures.append(f"p95_ms={p95} > {args.max_p95_ms}")

    report = {
        "passed": len(failures) == 0,
        "failures": failures,
        "n_aligned": n,
        "label_parity_pct": label_pct,
        "block_parity_pct": block_pct,
        "mean_abs_prob_diff": mean_diff,
        "max_abs_prob_diff": max_diff,
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "mismatches_sample": mismatches[:10],
    }
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


def cmd_renderer(args: argparse.Namespace) -> int:
    """Check whether multi-turn tokenization satisfies exact prefix extension."""
    rows = _load_jsonl_or_json(pathlib.Path(args.conversations))
    if args.pretokenized:
        # Format: [{"id": "...", "prefix_ids": [...], "full_ids": [...]}]
        violations = []
        for idx, r in enumerate(rows):
            pref = r["prefix_ids"]
            full = r["full_ids"]
            if full[: len(pref)] != pref:
                violations.append({"id": r.get("id", idx), "prefix_len": len(pref), "full_len": len(full)})
        report = {
            "passed": len(violations) == 0,
            "checked": len(rows),
            "violations": violations[:10],
            "remediation": (
                "Template is non-extending; prefix-expand multi-turn SFT trajectories and supervise LAST_ASSISTANT_MESSAGE only."
                if violations else "ok"
            ),
        }
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] else 1

    try:
        from transformers import AutoTokenizer  # type: ignore
    except ImportError as exc:
        print(json.dumps({"passed": False, "error": f"transformers required unless --pretokenized: {exc}"}, indent=2))
        return 1

    tok = AutoTokenizer.from_pretrained(args.tokenizer, trust_remote_code=True)
    violations = []
    checked = 0
    for idx, r in enumerate(rows):
        msgs = r.get("messages", r)
        if not isinstance(msgs, list) or len(msgs) < 4:
            continue
        checked += 1
        full_ids = tok.apply_chat_template(msgs, tokenize=True, add_generation_prompt=False)
        for cut in range(2, len(msgs), 2):
            pref_ids = tok.apply_chat_template(msgs[:cut], tokenize=True, add_generation_prompt=False)
            if full_ids[: len(pref_ids)] != pref_ids:
                violations.append({"idx": idx, "cut": cut, "prefix_len": len(pref_ids), "full_len": len(full_ids)})
                break
    report = {
        "passed": len(violations) == 0,
        "tokenizer": args.tokenizer,
        "checked": checked,
        "violations": violations[:10],
        "remediation": (
            "Template is non-extending; prefix-expand multi-turn SFT trajectories and supervise LAST_ASSISTANT_MESSAGE only."
            if violations else "ok"
        ),
    }
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


def cmd_coded_tokens(args: argparse.Namespace) -> int:
    try:
        from transformers import AutoTokenizer  # type: ignore
    except ImportError as exc:
        print(json.dumps({"passed": False, "error": f"transformers required for coded-tokens check: {exc}"}, indent=2))
        return 1

    tok = AutoTokenizer.from_pretrained(args.tokenizer, trust_remote_code=True)
    pref_ids = tok.encode(args.prefix, add_special_tokens=False)
    violations = []
    details = []
    for t in [x for x in args.tokens.split(",") if x]:
        tid = tok.encode(t, add_special_tokens=False)
        comb = tok.encode(args.prefix + t, add_special_tokens=False)
        ok = (len(tid) == 1) and (comb == pref_ids + tid)
        details.append({"token": t, "token_ids": tid, "combined_matches_concat": comb == pref_ids + tid, "ok": ok})
        if not ok:
            violations.append(t)
    report = {
        "passed": len(violations) == 0,
        "tokenizer": args.tokenizer,
        "prefix": args.prefix,
        "violations": violations,
        "details": details,
    }
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic training & serving contract gate.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_par = sub.add_parser("parity", help="Compare reference vs. candidate (e.g. BF16 vs. 4-bit MLX) predictions.")
    p_par.add_argument("--ref", required=True)
    p_par.add_argument("--cand", required=True)
    p_par.add_argument("--id-key", default="id")
    p_par.add_argument("--label-key", default="label")
    p_par.add_argument("--block-key", default="block")
    p_par.add_argument("--prob-key", default="p_attack")
    p_par.add_argument("--latency-key", default="lat_ms")
    p_par.add_argument("--min-label-parity", type=float, default=95.0)
    p_par.add_argument("--min-block-parity", type=float, default=98.0)
    p_par.add_argument("--max-mean-prob-diff", type=float, default=0.05)
    p_par.add_argument("--max-prob-diff", type=float, default=None, help="Fail if full-precision max |delta p| exceeds this threshold (e.g. 1e-12).")
    p_par.add_argument("--max-p50-ms", type=float, default=None)
    p_par.add_argument("--max-p95-ms", type=float, default=None, help="Fail if p95 latency in ms exceeds this threshold.")

    p_ren = sub.add_parser("renderer", help="Verify multi-turn chat template prefix-extension property.")
    p_ren.add_argument("--conversations", required=True)
    p_ren.add_argument("--tokenizer", default="")
    p_ren.add_argument("--pretokenized", action="store_true")

    p_tok = sub.add_parser("coded-tokens", help="Verify coded label single-token boundary invariance.")
    p_tok.add_argument("--tokenizer", required=True)
    p_tok.add_argument("--prefix", required=True)
    p_tok.add_argument("--tokens", required=True, help="Comma-separated single-token labels (e.g. Y,N or A,B,C).")

    args = ap.parse_args()
    if args.cmd == "parity":
        return cmd_parity(args)
    if args.cmd == "renderer":
        return cmd_renderer(args)
    if args.cmd == "coded-tokens":
        return cmd_coded_tokens(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
