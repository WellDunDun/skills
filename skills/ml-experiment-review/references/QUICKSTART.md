# Getting Started with Post-Training & Fine-Tuning

Use this quickstart before writing training code or renting GPUs. Pair `ml-experiment-review` (scientific discipline and deterministic audit gates) with an execution skill for your trainer stack (such as `huggingface/skills` `trl-training` / `hf-mem`, `unsloth`, or `fireworks-training`).

## Step 0 — Do You Even Need Fine-Tuning?

Before training a single step, build a small, clean, leakage-free **development split (`dev`)** and a strictly untouched **confirmation split**, then measure:
1. **Zero-shot / well-prompted base model** (your mandatory **Beat-Base veto**).
2. **Cheapest structural baseline** (simple heuristic, retrieval fix, or a `<1 ms` tabular GBDT/LR screener cascading to a frontier model when uncertain).

Only launch fine-tuning if the base model + clean prompt/harness fails your target quality, latency, or unit-cost budget.

## Step 1 — Pick the Simplest Method for Your Feedback Signal

| What you have | Start with | Watch out for |
|---|---|---|
| Clean input → target demonstrations (format, extraction, domain style) | **SFT (LoRA / QLoRA)** | Always check chat-template prefix extension (`check_model_contract.py renderer`), mask non-assistant tokens, and include an out-of-domain utility canary. |
| Pairwise preferences, refusal/safety tuning, or calibration | **DPO** | Pre-register an **SFT-free `Base -> DPO`** baseline so synthetic SFT doesn't silently add alignment tax. |
| Objective, deterministic verifier (unit tests, math grader, compiler, benchmark score) | **GRPO / RLVR** | Run `check_verifier_mutants.py` *first* — an agent will hack any weak verifier in minutes. |
| Fast routing, gating, or stall detection (`<1 ms`, `$0`) | **GBDT / Logistic cascade** | Often matches or beats fine-tuned small LLMs at 1,000× lower latency; always test before fine-tuning an LLM. |
| Stopping / restart / pruning controller for agent loops | **Observability check first** | Only works when the task emits **intermediate verified quantitative scores** (`n_evals > 0`). On pass/fail tasks with no live score, auto-abstain (`CONTINUE`) — early failure prediction sits near chance. |

## Step 2 — Route Compute by Stage

1. **Local CPU / Apple Silicon (`$0`):** Corpus hygiene, verifier mutation tests, GBDT/LR baselines, and `mlx-lm` / `llama.cpp` parity checks.
2. **Single GPU / Colab (`Unsloth` / `TRL` + `hf-mem`):** Estimate VRAM before downloading, overfit a tiny clean batch (16–32 examples) to verify loss and gradients, then run a short **cheap calibration** (3 log-spaced LRs × 20–25 steps on `dev`) before full training.
3. **Managed Cloud / MoE RL (`Fireworks` / `Tinker`):** Reserve for large models (`30B+` / MoE), long-context RLVR, or custom losses — only after your `dev` baseline, data, and verifier pass every local gate.

## Step 3 — Run the 5 Gates in Order

1. **Data & shortcuts:** `scripts/audit_corpus.py` (catch duplicates, leakage, banned tokens, and Naive Bayes lexical shortcuts).
2. **Verifier integrity:** `scripts/check_verifier_mutants.py` (`nop` fails, `oracle` passes, every broken/hacked mutant fails).
3. **Model & runtime contract:** `scripts/check_model_contract.py` (`renderer`, `coded-tokens`, and served-runtime `parity`).
4. **Statistical reality check:** `scripts/paired_stats.py` (paired/clustered CIs, exact/Monte Carlo `(1 + k) / (B + 1)` p-values, and verbatim failure IDs).
5. **Release & paper hygiene:** `scripts/audit_release.py` (manifest alignment, checksums, and zero hardcoded/stale numbers).

## Recommended Companion Skills

Install an execution skill alongside `ml-experiment-review` for a complete end-to-end post-training workflow:
- **Hugging Face (`huggingface/skills`):** `trl-training`, `hf-mem`, `huggingface-datasets`, `huggingface-trackio`
- **Single-GPU local / Colab:** `unsloth-finetuning`
- **Managed cloud training:** `fireworks-training` (`research`, `configure`, `debug`)
