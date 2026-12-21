# Daniel Petro Skills

Small, composable Agent Skills by [Daniel Petro](https://www.danielpetro.dev/) for video storytelling, product education, agent-native CLIs, better agent feedback loops, sharper design judgment, and reliable verification.

Use them to help users learn a product, discover how a repo builds, prove changes with the right checks, and leave future agents with a loop they can run.

## Quickstart

Install it with the skills installer:

```sh
npx skills@latest add WellDunDun/skills
```

Then select the skills you want to install in your coding agent.

## Why these skills exist

Agents work better when each project has a clear feedback loop. Most failures come from guessing commands, skipping runtime checks, or finishing without evidence that the changed behavior works.

The skills in this repo make those loops explicit through agent prompts, project checks, and reviewable evidence. They also help agents turn verified product behavior into help articles, guided learning, and email lessons so users can reach a useful result and recover when stuck.

## Skills

- **[ai-video-storytelling](./skills/ai-video-storytelling/SKILL.md)**. Develop an AI video idea that works in a rough cut, then tune the timing, tension, and payoff before polishing it.
- **[ci-optimize](./skills/ci-optimize/SKILL.md)**. Reduces CI waste and time to trustworthy feedback by measuring run volume, queues, checkout, caching, waiting runners, and test reliability while preserving required checks.
- **[create-product-learning](./skills/create-product-learning/SKILL.md)** — Creates a connected help center, step-through learning paths, contextual onboarding, and email lessons from actual product behavior. Use it to prepare launch education, guide users to their first useful result, and address repeat support questions.
- **[design-agent-native-cli](./skills/design-agent-native-cli/SKILL.md)**. Designs and audits CLIs for reliable agent use through non-interactive commands, structured output, safe retries, discoverable contracts, and recoverable workflows.
- **[design-agent-prompt-loop](./skills/design-agent-prompt-loop/SKILL.md)** — Designs autonomous prompting loops that let coding agents drive their own next steps, handoffs, reviews, and verification prompts. Use it when you want agents to keep moving without repeated follow-up prompts.
- **[flutter-design-taste](./skills/flutter-design-taste/SKILL.md)** — Shapes high-taste Flutter UI implementation with product fit, Material and Cupertino choices, theme tokens, motion, accessibility, and performance references.
- **[ml-experiment-review](./skills/ml-experiment-review/SKILL.md)** — Designs applied ML, LLM fine-tuning, and agent post-training comparisons (`SFT`, `DPO`, `GRPO`/RLVR, GBDT cascades, and stopping controllers), includes a Day-0 [Post-Training & Fine-Tuning Quickstart](./skills/ml-experiment-review/references/QUICKSTART.md) designed to pair with [TraceVet](https://github.com/WellDunDun/tracevet) and execution skills (`huggingface/skills`, Unsloth, Fireworks), and enforces deterministic Python stdlib gates for corpus hygiene, verifier mutation testing, model/runtime parity, paired/clustered statistics, and release/arXiv audits.
- **[product-hunt-launch](./skills/product-hunt-launch/SKILL.md)** — Draft or audit a Product Hunt launch, from positioning and screenshots to Maker comments and launch-day outreach.
- **[setup-build-verify-loop](./skills/setup-build-verify-loop/SKILL.md)** — Sets up project-specific build, test, runtime, and evidence verification loops for AI agents. Use it when onboarding a repo, documenting build/test commands, creating `AGENTS.md` instructions, or turning an ad hoc workflow into a repeatable loop.

`ci-optimize` replaces `ci-cost-trim` and `ci-throughput`. If you installed either earlier, install the combined skill with `npx skills add WellDunDun/skills --skill ci-optimize` and remove the old local copies to avoid duplicate instructions.

## Related projects

- **[Arabic poetry](https://github.com/WellDunDun/arabic-poetry)** — A separate collaborative skill for writing, revising, explaining, and analyzing classical and modern Arabic poetry. Install it from its own repository.

## License

MIT. See [LICENSE](./LICENSE).
