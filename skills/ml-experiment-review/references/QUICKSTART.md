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

1. **Data, lineage & causal hygiene:** `tracevet lint train.jsonl --holdout dev.jsonl --strict` (`TL001`–`TL007`, including lineage keys & causal timestamps; or zero-install `scripts/audit_corpus.py`). Use `tracevet scrub` to clean ref tags, duplicates, and holdout overlaps with a SHA-256 receipt, and `tracevet gate` to block training scripts on 1-byte dataset/verifier drift.
2. **Verifier & judge integrity:** `tracevet qualify controls.json --cmd "..." --repeats 3` (`VQ001`–`VQ006` 5-control suite) and/or `scripts/check_verifier_mutants.py` (`nop` fails, `oracle` passes, every broken/hacked mutant fails).
3. **Model, adapter & runtime contract:** `tracevet adapter-check` (`AD001`–`AD003` for safetensors rank/scale/provenance and merge-norm controls) + `scripts/check_model_contract.py` (`renderer`, `coded-tokens`, and served-runtime `parity`, checking raw `max |Δp|` before enabling prefix caching on hybrid SSM/attention models and checking pass-count stability on looped architectures). Cap full DEV eval calls (`<= 20` during iterative construction), watch AdamW sharp-basin instability when resuming calibrated checkpoints, and prefer ablation/Integrated Gradients over local-gradient attribution patching on saturated gates.
4. **Statistical reality check:** `scripts/paired_stats.py` (paired/clustered CIs, exact/Monte Carlo `(1 + k) / (B + 1)` p-values, and verbatim failure IDs).
5. **Release & paper hygiene:** `scripts/audit_release.py` (manifest alignment, checksums, and zero hardcoded/stale numbers).

## Recommended Companion Skills & Tools

Install these alongside `ml-experiment-review` for a complete end-to-end post-training workflow:
- **Pre-flight trace linting, verifier qualification & SHA-256 project gates ([WellDunDun/tracevet](https://github.com/WellDunDun/tracevet)):** `pip install tracevet` / `npx tracevet` + `npx skills add WellDunDun/tracevet -g -s tracevet tracevet-setup`
- **Budget-capped numeric & Pareto HPO ([optuna/optuna](https://github.com/optuna/optuna)):** TPE for scalar knobs on plateaus, NSGA-II for quality × cost Pareto curves, Hyperband / `WilcoxonPruner` for early stopping and paired mid-eval pruning
- **Hugging Face (`huggingface/skills`):** `trl-training`, `hf-mem`, `huggingface-datasets`, `huggingface-trackio`
- **Single-GPU local / Colab:** `unsloth-finetuning`
- **Managed cloud training:** `fireworks-training` (`research`, `configure`, `debug`)
