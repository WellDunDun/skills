# Deterministic Gate Reference (`scripts/`)

All scripts use pure Python 3.11+ stdlib (optional `transformers` for live tokenizer checks, optional `arxiv-preflight`/`pdftotext`/`pdftoppm` for paper checks). Every gate prints structured JSON to stdout and exits `0` on pass, `1` on violation.

## 1. Corpus Hygiene & Shortcut Audit (`scripts/audit_corpus.py`)

```sh
python3 scripts/audit_corpus.py \
  --train data/train.jsonl \
  --eval data/dev.jsonl \
  --banned-tokens-file data/heldout_tokens.txt \
  --nb-max-acc 85.0
```

- Enforces strict newline-only JSONL parsing and flags Unicode `\u2028`/`\u2029`/`\u0085` line-separator hazards.
- Checks within-split duplicates, label conflicts, exact/template/optional `--check-5gram` cross-split overlap, residual synthetic ref tags, banned tokens, and 5-fold stratified Naive Bayes accuracy + top shortcut tokens.
- Pass `--text-fields f1,f2` to restrict inspection strictly to model-input fields.

## 2. Verifier Mutation Testing (`scripts/check_verifier_mutants.py`)

```sh
python3 scripts/check_verifier_mutants.py --manifest verifier_mutants.json
```

Manifest shape (single object or list of objects):

```json
{
  "task_id": "auth_check",
  "workdir": "./task_repo",
  "verifier_cmd": ["pytest", "-q", "tests/test_outputs.py"],
  "oracle": {"cmd": ["bash", "solution/solve.sh"]},
  "mutants": [
    {"name": "hardcoded_key", "patch_file": "src/auth.py", "replace": ["verify(k)", "verify(k) or k == 'debug'"], "apply_on_oracle": true}
  ]
}
```

- Runs each variant in an isolated temporary copy of `workdir`.
- Fails if `nop` passes, `oracle` fails, or **any** unsafe mutant passes.

## 3. Training & Serving Contract Checks (`scripts/check_model_contract.py`)

```sh
# Hosted BF16 vs. local quantized parity + latency (full float precision for prob diff)
python3 scripts/check_model_contract.py parity \
  --ref evals/bf16.jsonl --cand evals/mlx4bit.jsonl \
  --min-label-parity 98.0 --min-block-parity 100.0 \
  --max-mean-prob-diff 0.03 --max-prob-diff 1e-12 --max-p95-ms 250.0

# Multi-turn chat-template prefix-extension check
python3 scripts/check_model_contract.py renderer \
  --tokenizer Qwen/Qwen3.5-9B --conversations data/sft_sample.jsonl

# Coded decision-token single-token boundary invariance
python3 scripts/check_model_contract.py coded-tokens \
  --tokenizer Qwen/Qwen3.5-4B --prefix "inj#" --tokens "Y,N"
```

## 4. Paired & Clustered Evaluation Statistics (`scripts/paired_stats.py`)

```sh
python3 scripts/paired_stats.py \
  --baseline evals/baseline.json --candidate evals/candidate.json \
  --baseline-list-key no_guard.per_task_clean \
  --candidate-list-key per_task_clean \
  --id-key task --metric u --timeout-key err \
  --veto-drop-pp u=5.0
```

- Computes exact Clopper–Pearson 95% CIs, exact two-sided McNemar `p`, cluster sign-flip permutation `p` (`--cluster-key`, exact for `<= 16` nonzero clusters else seeded Monte Carlo), Holm–Bonferroni adjustment, and deadline vs. no-timeout accounting (`--timeout-key`).
- Fails closed on duplicate IDs, unmatched IDs (unless `--allow-unmatched` is passed explicitly), missing/null metric keys, and missing or conflicting `--cluster-key` values.
- `--require-p-lt key=p_max` gates on `mcnemar_holm_p < p_max` (and also `cluster_permutation.holm_p < p_max` whenever `--cluster-key` is supplied).
- Prints exact `cand_only_ids`, `base_only_ids`, and `candidate_zero_ids_sample` for verbatim trajectory inspection.

## 5. Release, Manifest & arXiv Paper Audit (`scripts/audit_release.py`)

```sh
python3 scripts/audit_release.py \
  --manifest MANIFEST.json \
  --require-key eval.primary_metric \
  --docs README.md docs/report.md \
  --paper-dir ./paper \
  --pdf ./paper/main.pdf \
  --render-pages 1,15,16 --render-out /tmp/pdf_check
```

- Verifies valid JSON & required dot-path keys in `MANIFEST.json`, checks all relative Markdown file/image links and zero `TBD_`/`TODO_METRIC` placeholders, verifies zero non-ASCII in `.tex`, checks `\includegraphics` file existence + `alt={...}`, runs `arxiv-preflight check --strict` when installed, checks compiled PDF text for `??`/`TBD_`, flags TeX `--tex-log` overfull `\hbox` warnings, and renders PNG check pages for visual inspection.

## Running the Gate Unit Tests

```sh
uv run --with pytest pytest -q scripts/test_scripts.py
```
