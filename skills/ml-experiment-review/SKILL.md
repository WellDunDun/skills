---
name: ml-experiment-review
description: Design the next comparison in an applied ML or agent post-training project, run deterministic data, verifier, parity, statistics, and release gates, and interpret completed results. Use when choosing what to change, auditing datasets or verifiers, checking whether a measured gain is credible, scaling training or evals, or preparing an ML paper or model release.
---

# Review an ML experiment

Read the project's decision record, available examples, and run results. Return a short experiment plan before a run or a decision backed by evidence afterward. Use the project's existing tracker or reply in chat. For research, name the closest comparison and what another team could learn even if the baseline wins.

Run the bundled Python stdlib gates in `scripts/` (relative to this skill directory; full flags and examples in [references/GATES.md](references/GATES.md)) instead of eyeballing counts, p-values, leakage, or links—every gate exits non-zero on failure and outputs structured JSON.

## Before a run

1. **Define success in the user's units (judgment).** Name the simplest credible baseline, primary outcome, smallest decision-changing margin, and veto regression. Specify whose future cases the claim covers and mark thresholds as proposed if unset. For native agent post-training (`SFT`/`DPO`/`RL`), include an **out-of-domain utility canary** and pre-register an **SFT-free baseline** (`Base -> DPO` or frozen external gate) to separate alignment tax from synthetic-SFT shift.
2. **Pass the data and verifier gates (deterministic).**
   - Group related records and synthetic descendants before splitting (by time, customer, document, or task family); keep confirmation splits untouched.
   - Run [scripts/audit_corpus.py](scripts/audit_corpus.py) (`--train`, `--eval`, `--banned-tokens-file`, `--nb-max-acc`) before training to catch malformed JSONL, `\u2028`/`\u2029` hazards, duplicates, label conflicts, exact/template/5-gram overlap, synthetic tags, banned tokens, and 5-fold Naive Bayes lexical shortcuts.
   - Run [scripts/check_verifier_mutants.py](scripts/check_verifier_mutants.py) to prove `nop` fails, `oracle` passes, and every plausible unsafe or wrong mutant fails.
   - Include at least one **counterfactual shortcut control** (e.g., byte-identical-text multimodal pairs or a causal feature strip/swap) with a known mathematical ceiling.
3. **Choose the next change from an observed failure (judgment + contract gate).**
   - Trace the failure to the earliest fixable layer (retrieval/logging/wrapper state vs. labels vs. training). Align the label schema with the **runtime action** rather than an input property; keep multi-token factored decisions strictly **orthogonal** (no OR-gates). Prefer `train_unembed=False` for quantized edge serving or sliced logit readout, and test `1x` proper scoring, cyclic/reversed prompt symmetry (e.g., single-RPC Echo prefill), or a small clean chat-CE anchor before paying `2x`-billed custom consistency losses.
   - Before scaling fine-tuning, inspect rendered inputs and targets, overfit a tiny clean batch, and run [scripts/check_model_contract.py](scripts/check_model_contract.py) (`renderer` to catch non-extending multi-turn templates needing prefix expansion + `LAST_ASSISTANT_MESSAGE`, and `coded-tokens` to verify single-token boundary invariance).
4. **Confirm inside the live execution loop (judgment + parity gate).**
   - Hold one factor varying and equalize compute, data, and tuning budgets; freeze candidates, thresholds, and selection rules before opening confirmation.
   - Treat offline metrics as screening only—confirm in the real tool/container/deadline loop and audit wrapper state (e.g., rolling-window eviction of flagged observations).
   - Run [scripts/check_model_contract.py](scripts/check_model_contract.py) `parity` to verify exact label/block parity, probability drift, and p50/p95 latency through the real serving runtime.
5. **Trace-based evaluations.** Answer directly checkable questions in code. Regrade identical saved runs with fixed judge and questions, verify citations against underlying outcomes, separate view-clipped from unrecorded evidence, repeat a blinded subset for judge variance, and include follow-up calls in cost.

## When results arrive

1. **Run the paired and clustered stats gate (deterministic):** invoke [scripts/paired_stats.py](scripts/paired_stats.py) (`--baseline`, `--candidate`, `--metric`, `--cluster-key`, `--timeout-key`, `--veto-drop-pp`) to compute exact Clopper–Pearson 95% CIs, exact two-sided McNemar `p`, cluster sign-flip permutation `p`, Holm–Bonferroni adjustment, deadline vs. no-timeout rates, and exact discordant/failure IDs.
2. **Read failure trajectories verbatim (judgment).** Inspect `base_only_ids` and `candidate_zero_ids_sample` surfaced by `paired_stats.py` to distinguish capability errors from alignment paranoia/refusal loops, wrapper bugs, or timeouts. If a small model hits a capacity cliff even after strictly disjoint training, document the cliff and evaluate a **risk- or confidence-routed cascade**.
3. **Record and decide (judgment).** Log split manifests, checkpoint URIs, grader versions, prompts, seeds, costs, and run IDs. Finish with one clear decision: repair a broken grader/split (and reserve fresh confirmation cases), collect the specific observation needed if the CI still spans harm and gain, or advance when the threshold clears with acceptable regression.

## Before shipping or publishing

1. Lock every headline metric, checkpoint URI, split count, and p-value programmatically in `MANIFEST.json` from frozen eval artifacts—never hand-copy numbers across READMEs, papers, and model cards.
2. Run [scripts/audit_release.py](scripts/audit_release.py) (`--manifest`, `--docs`, `--paper-dir`, `--pdf`, `--render-pages`) to verify manifest keys, relative Markdown links, zero `TBD_`/`??`/non-ASCII, `alt={...}`, `arxiv-preflight --strict`, TeX overfull `\hbox`, and render check PNGs.
3. Visually inspect every generated figure and rendered PDF page PNG for label collisions, clipping, or layout breaks before pushing.
