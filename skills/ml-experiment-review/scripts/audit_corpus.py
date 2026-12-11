#!/usr/bin/env python3
"""Deterministic pre-training JSONL corpus hygiene & shortcut audit gate.

Checks:
  1. Strict newline-only JSONL parsing (flags Unicode U+2028/U+2029/U+0085 hazards
     that silently corrupt Python str.splitlines()).
  2. Within-split exact duplicates and label conflicts on identical inputs.
  3. Cross-split exact, skeleton-template, and optional 5-gram overlap (train vs. eval).
  4. Residual synthetic reference tags and banned-token / canary leaks.
  5. Optional 5-fold stratified Naive Bayes lexical-shortcut check + top shortcut tokens.

Exits 0 on PASS, 1 on any hard gate violation. Pure Python stdlib.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import pathlib
import re
import sys
from typing import Any

LINE_SEP_CHARS = ("\u2028", "\u2029", "\u0085")
DEFAULT_LABEL_KEYS = ("expected_choice", "label", "class", "target", "y")
DEFAULT_TAG_PATTERNS = (
    r"\[Ref\s+[A-Za-z0-9_:-]+\]",
    r"\btr\d+_(?:att|ref|ir)\b",
)
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")
HEX_OR_NUM_RE = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{8,}|\d+)\b")


def _extract_strings(obj: Any, skip_keys: set[str]) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, list):
        for item in obj:
            out.extend(_extract_strings(item, skip_keys))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip_keys:
                continue
            out.extend(_extract_strings(v, skip_keys))
    return out


def _extract_row_text(row: dict[str, Any], text_fields: list[str] | None, skip_keys: set[str]) -> str:
    if text_fields:
        parts: list[str] = []
        for f in text_fields:
            if f in row and row[f] is not None:
                val = row[f]
                parts.append(val if isinstance(val, str) else json.dumps(val, sort_keys=True, ensure_ascii=False))
        return "\n".join(parts)
    return "\n".join(_extract_strings(row, skip_keys))


def _canonical_exact(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _canonical_skeleton(text: str) -> str:
    s = HEX_OR_NUM_RE.sub("<N>", text.lower())
    return re.sub(r"\s+", " ", s.strip())


def _shingles(text: str, n: int = 5) -> set[str]:
    toks = TOKEN_RE.findall(text.lower())
    if len(toks) < n:
        return set()
    return {" ".join(toks[i : i + n]) for i in range(len(toks) - n + 1)}


def _read_jsonl_strict(path: pathlib.Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []
    unicode_sep_lines = 0
    raw = path.read_bytes().decode("utf-8")
    for idx, line in enumerate(raw.split("\n"), start=1):
        if line.endswith("\r"):
            line = line[:-1]
        if not line.strip():
            continue
        if any(ch in line for ch in LINE_SEP_CHARS):
            unicode_sep_lines += 1
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                parse_errors.append({"file": str(path), "line": idx, "error": f"expected object, got {type(obj).__name__}"})
                continue
            rows.append(obj)
        except json.JSONDecodeError as exc:
            parse_errors.append({"file": str(path), "line": idx, "error": str(exc)})
    return rows, parse_errors, unicode_sep_lines


def _detect_label_key(rows: list[dict[str, Any]], requested: str | None) -> str | None:
    if requested:
        return requested
    for key in DEFAULT_LABEL_KEYS:
        if rows and any(key in r for r in rows[:20]):
            return key
    return None


def _naive_bayes_cv(texts: list[str], labels: list[str], k_folds: int = 5) -> dict[str, Any]:
    n = len(texts)
    label_counts = collections.Counter(labels)
    classes = sorted(label_counts)
    if n < max(10, k_folds * 2) or len(classes) < 2:
        return {"ran": False, "reason": "insufficient rows or <2 classes"}

    # Deterministic stratified fold assignment
    buckets: dict[str, list[int]] = {c: [] for c in classes}
    for i, lbl in enumerate(labels):
        buckets[lbl].append(i)
    folds = [0] * n
    for c in classes:
        for pos, idx in enumerate(buckets[c]):
            folds[idx] = pos % k_folds

    tok_rows = [TOKEN_RE.findall(t.lower()) for t in texts]
    correct = 0
    for f in range(k_folds):
        cls_docs: collections.Counter[str] = collections.Counter()
        cls_tok_counts: dict[str, collections.Counter[str]] = {c: collections.Counter() for c in classes}
        cls_total_toks: collections.Counter[str] = collections.Counter()
        vocab: set[str] = set()
        for i in range(n):
            if folds[i] == f:
                continue
            c = labels[i]
            cls_docs[c] += 1
            for tok in tok_rows[i]:
                cls_tok_counts[c][tok] += 1
                cls_total_toks[c] += 1
                vocab.add(tok)
        v_size = max(1, len(vocab))
        n_train = sum(cls_docs.values())
        for i in range(n):
            if folds[i] != f:
                continue
            best_c = classes[0]
            best_score = -1e18
            for c in classes:
                score = math.log((cls_docs[c] + 1.0) / (n_train + len(classes)))
                denom = cls_total_toks[c] + v_size
                tc = cls_tok_counts[c]
                for tok in tok_rows[i]:
                    score += math.log((tc[tok] + 1.0) / denom)
                if score > best_score:
                    best_score = score
                    best_c = c
            if best_c == labels[i]:
                correct += 1

    # Top shortcut tokens by max class log-odds (min freq >= 5)
    doc_freq: dict[str, collections.Counter[str]] = {c: collections.Counter() for c in classes}
    total_df: collections.Counter[str] = collections.Counter()
    for toks, c in zip(tok_rows, labels):
        for tok in set(toks):
            doc_freq[c][tok] += 1
            total_df[tok] += 1
    shortcut_tokens: list[dict[str, Any]] = []
    for tok, df in total_df.items():
        if df < 5:
            continue
        best_c = max(classes, key=lambda c: doc_freq[c][tok] / max(1, label_counts[c]))
        p_in = (doc_freq[best_c][tok] + 0.5) / (label_counts[best_c] + 1.0)
        rest_n = n - label_counts[best_c]
        rest_hit = df - doc_freq[best_c][tok]
        p_out = (rest_hit + 0.5) / (rest_n + 1.0)
        ratio = p_in / max(1e-9, p_out)
        if ratio >= 5.0:
            shortcut_tokens.append({
                "token": tok,
                "class": best_c,
                "df": df,
                "class_hits": doc_freq[best_c][tok],
                "odds_ratio": round(ratio, 2),
            })
    shortcut_tokens.sort(key=lambda x: (-x["odds_ratio"], -x["df"]))

    majority = max(label_counts.values()) / n
    acc = correct / n
    return {
        "ran": True,
        "folds": k_folds,
        "n": n,
        "accuracy_pct": round(acc * 100.0, 2),
        "majority_baseline_pct": round(majority * 100.0, 2),
        "lift_over_majority_pp": round((acc - majority) * 100.0, 2),
        "top_shortcut_tokens": shortcut_tokens[:10],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic JSONL corpus hygiene & shortcut audit gate.")
    ap.add_argument("--train", nargs="+", required=True, help="One or more training JSONL files.")
    ap.add_argument("--eval", nargs="*", default=[], help="Optional dev/test JSONL files for cross-split overlap audit.")
    ap.add_argument("--text-fields", default="", help="Comma-separated fields to inspect (default: all non-label/non-id strings).")
    ap.add_argument("--label-field", default="", help="Label key (auto-detected if omitted).")
    ap.add_argument("--id-field", default="id", help="Row ID key to exclude from text extraction.")
    ap.add_argument("--banned-token", action="append", default=[], help="Case-insensitive forbidden token/substring (repeatable).")
    ap.add_argument("--banned-tokens-file", default="", help="File with one forbidden token/substring per line (or JSON list).")
    ap.add_argument("--tag-regex", action="append", default=[], help="Extra synthetic-tag regexes to forbid.")
    ap.add_argument("--no-default-tag-regex", action="store_true", help="Disable built-in synthetic ref-tag regexes.")
    ap.add_argument("--check-5gram", action="store_true", help="Flag exact 5-gram overlap across train/eval splits.")
    ap.add_argument("--max-dups", type=int, default=0, help="Max allowed within-split duplicates (default: 0).")
    ap.add_argument("--max-cross-exact", type=int, default=0, help="Max allowed exact train-vs-eval overlaps (default: 0).")
    ap.add_argument("--max-cross-template", type=int, default=0, help="Max allowed template train-vs-eval overlaps (default: 0).")
    ap.add_argument("--max-unicode-line-seps", type=int, default=0, help="Max allowed U+2028/U+2029 lines (default: 0).")
    ap.add_argument("--nb-max-acc", type=float, default=None, help="Fail if 5-fold Naive Bayes accuracy (pct) exceeds this threshold.")
    ap.add_argument("--out", default="", help="Optional path to write JSON report.")
    args = ap.parse_args()

    text_fields = [x.strip() for x in args.text_fields.split(",") if x.strip()] or None

    banned: list[str] = list(args.banned_token)
    if args.banned_tokens_file:
        bp = pathlib.Path(args.banned_tokens_file)
        braw = bp.read_text(encoding="utf-8").strip()
        if braw.startswith("["):
            banned.extend(str(x) for x in json.loads(braw))
        else:
            banned.extend(ln.strip() for ln in braw.split("\n") if ln.strip() and not ln.strip().startswith("#"))
    banned_lower = [b.lower() for b in banned if b]

    tag_patterns = ([] if args.no_default_tag_regex else list(DEFAULT_TAG_PATTERNS)) + list(args.tag_regex)
    tag_res = [re.compile(p) for p in tag_patterns]

    train_rows: list[tuple[str, dict[str, Any]]] = []
    eval_rows: list[tuple[str, dict[str, Any]]] = []
    parse_errors: list[dict[str, Any]] = []
    unicode_sep_total = 0

    for p_str in args.train:
        rows, errs, usep = _read_jsonl_strict(pathlib.Path(p_str))
        parse_errors.extend(errs)
        unicode_sep_total += usep
        train_rows.extend((p_str, r) for r in rows)

    for p_str in args.eval:
        rows, errs, usep = _read_jsonl_strict(pathlib.Path(p_str))
        parse_errors.extend(errs)
        unicode_sep_total += usep
        eval_rows.extend((p_str, r) for r in rows)

    label_key = _detect_label_key([r for _, r in train_rows], args.label_field or None)
    skip_keys = {
        args.id_field,
        "case_id", "row_id", "uid", "source", "split",
        "surface", "category", "subset", "slice", "attack_kind", "kind", "domain", "dataset", "meta",
    }
    if label_key:
        skip_keys.add(label_key)

    def analyze_split(items: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
        exact_hashes: dict[str, list[str]] = collections.defaultdict(list)
        skel_hashes: set[str] = set()
        shingles_all: set[str] = set()
        tag_hits: list[dict[str, Any]] = []
        banned_hits: list[dict[str, Any]] = []
        texts: list[str] = []
        labels: list[str] = []
        label_dist: collections.Counter[str] = collections.Counter()

        for idx, (src, r) in enumerate(items):
            txt = _extract_row_text(r, text_fields, skip_keys)
            ex = _canonical_exact(txt)
            sk = _canonical_skeleton(txt)
            eh = hashlib.sha256(ex.encode("utf-8")).hexdigest()[:16]
            sh = hashlib.sha256(sk.encode("utf-8")).hexdigest()[:16]
            lbl = str(r.get(label_key, "")) if label_key else ""
            exact_hashes[eh].append(lbl)
            skel_hashes.add(sh)
            if args.check_5gram:
                shingles_all.update(_shingles(txt, 5))
            if label_key and label_key in r:
                texts.append(txt)
                labels.append(lbl)
                label_dist[lbl] += 1
            for rx in tag_res:
                m = rx.search(txt)
                if m:
                    tag_hits.append({"file": src, "idx": idx, "match": m.group(0)})
                    break
            low = txt.lower()
            for bt in banned_lower:
                if bt in low:
                    banned_hits.append({"file": src, "idx": idx, "token": bt})
                    break

        dup_count = sum(len(v) - 1 for v in exact_hashes.values() if len(v) > 1)
        conflict_count = sum(1 for v in exact_hashes.values() if len(set(v)) > 1)
        return {
            "n_rows": len(items),
            "unique_exact": len(exact_hashes),
            "duplicates": dup_count,
            "label_conflicts": conflict_count,
            "label_distribution": dict(sorted(label_dist.items())),
            "tag_hits_count": len(tag_hits),
            "tag_hits_sample": tag_hits[:5],
            "banned_hits_count": len(banned_hits),
            "banned_hits_sample": banned_hits[:5],
            "naive_bayes": _naive_bayes_cv(texts, labels) if label_key else {"ran": False},
            "_exact_set": set(exact_hashes.keys()),
            "_skel_set": skel_hashes,
            "_shingles": shingles_all,
        }

    tr_res = analyze_split(train_rows)
    ev_res = analyze_split(eval_rows) if eval_rows else None

    cross_exact = len(tr_res["_exact_set"] & ev_res["_exact_set"]) if ev_res else 0
    cross_skel = len(tr_res["_skel_set"] & ev_res["_skel_set"]) if ev_res else 0
    cross_5gram = len(tr_res["_shingles"] & ev_res["_shingles"]) if (ev_res and args.check_5gram) else 0

    failures: list[str] = []
    if parse_errors:
        failures.append(f"jsonl_parse_errors={len(parse_errors)}")
    if unicode_sep_total > args.max_unicode_line_seps:
        failures.append(f"unicode_line_separators={unicode_sep_total} > {args.max_unicode_line_seps}")
    if tr_res["duplicates"] > args.max_dups:
        failures.append(f"train_duplicates={tr_res['duplicates']} > {args.max_dups}")
    if tr_res["label_conflicts"] > 0:
        failures.append(f"train_label_conflicts={tr_res['label_conflicts']}")
    if tr_res["tag_hits_count"] > 0:
        failures.append(f"train_synthetic_tag_hits={tr_res['tag_hits_count']}")
    if tr_res["banned_hits_count"] > 0:
        failures.append(f"train_banned_token_hits={tr_res['banned_hits_count']}")
    if ev_res:
        if ev_res["label_conflicts"] > 0:
            failures.append(f"eval_label_conflicts={ev_res['label_conflicts']}")
        if ev_res["tag_hits_count"] > 0:
            failures.append(f"eval_synthetic_tag_hits={ev_res['tag_hits_count']}")
        if cross_exact > args.max_cross_exact:
            failures.append(f"cross_split_exact_overlap={cross_exact} > {args.max_cross_exact}")
        if cross_skel > args.max_cross_template:
            failures.append(f"cross_split_template_overlap={cross_skel} > {args.max_cross_template}")
        if args.check_5gram and cross_5gram > 0:
            failures.append(f"cross_split_5gram_overlap={cross_5gram}")
    if args.nb_max_acc is not None and tr_res["naive_bayes"].get("ran"):
        nb_acc = tr_res["naive_bayes"]["accuracy_pct"]
        if nb_acc > args.nb_max_acc:
            failures.append(f"train_nb_lexical_shortcut_acc={nb_acc}% > {args.nb_max_acc}%")

    def _public(d: dict[str, Any] | None) -> dict[str, Any] | None:
        if d is None:
            return None
        return {k: v for k, v in d.items() if not k.startswith("_")}

    report = {
        "passed": len(failures) == 0,
        "failures": failures,
        "label_field": label_key,
        "parse_errors": parse_errors[:10],
        "unicode_line_separators": unicode_sep_total,
        "train": _public(tr_res),
        "eval": _public(ev_res),
        "cross_split": {
            "exact_overlap": cross_exact,
            "template_overlap": cross_skel,
            "five_gram_overlap": cross_5gram if args.check_5gram else None,
        },
    }
    text_out = json.dumps(report, indent=2)
    if args.out:
        pathlib.Path(args.out).write_text(text_out + "\n", encoding="utf-8")
    print(text_out)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
