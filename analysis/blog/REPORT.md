# Are We Overengineering Coding Harnesses?

Modern coding agents rely on harnesses that provide explicit guidance for planning, verification, error recovery, and tool execution. These tips were added to earlier generations of models to improve their performance on long-horizon tasks, but in practice, it is unclear how much of this scaffolding still improves performance of current frontier models and how much just adds token overhead. Anthropic's recent work<sup><a href="https://claude.dev/blog/unhobbling-agent-harnesses/">1</a></sup> demonstrates that several forms of prescriptive guidance can increase execution costs without improving task performance. What remains less understood is how this overhead arises, how model training influences dependence on external scaffolding, and how much of the harness can be removed without compromising performance.

We investigate these questions through systematic harness ablations across Claude and GPT models, multiple reasoning effort levels, and production coding harnesses including Codex and OpenCode. On Terminal-Bench tasks, Claude and GPT models with these extraneous harness steps removed left verifier scores essentially unchanged, while reducing total token usage by 25 to 30%. Component ablations showed that verification and planning accounted for most of this overhead on input tokens. We believe the models have internalized the behaviors prompted by these harnesses over numerous iterations of RL runs. To test this, we evaluated seven open-weight models from before and after the reinforcement learning era on a local coding suite. Pre-agentic RL models experience an approximately 18-percentage-point decline in mean verifier scores without harness guidance and saved almost no tokens, while modern RL models maintained their scores and cut tokens by 42%. This work shows that in future harnesses, we can remove these extraneous functions, increasing token efficiency, without any new data or architectures, and motivates a broader investigation into how harness dependence evolves throughout model training.

## Custom Harness

We set up each model on its own Linux shell inside a Docker container, following standard practices for Terminal-Bench evaluations. We compared two harnesses on paired tasks from Terminal-Bench 4.1, graded by an independent verifier. Mirroring the behavioral scaffolding common in coding-agent harnesses used on these benchmarks, the **full** harness adds an upfront planning call whose plan remains in context, behavioral tips (exploring first, making focused edits, testing edge cases, respecting constraints, and adapting on errors), and a verification gate that asks the model to recheck its work once it initially says `DONE`. The **bare** harness removes all of these functions, retaining only the shell loop and output truncation.

Figure 1 compares mean verifier scores and total token change between the full and bare harnesses across six Claude models and three GPT models.

![](figures/frontier_overview.png)

For both Claude and GPT, there was no noticeable difference between the performance of models on the same task with the full and bare harnesses. At the same time, models under the bare harness used 25.5% fewer tokens on Claude and 50.8% fewer across GPT.

Figure 2 breaks mean token usage into input and output tokens for Claude and GPT-6.3 Astra.

![](figures/token_breakdown.png)

This reduction occurs because multi-turn agents re-read the entire accumulated conversation on every model call. Across both cohorts, more than 96% of the saved tokens are input tokens rather than output tokens. Removing the upfront planning call and the verification gate reduces the number of turns, and because the verification gate fires at the end of a trajectory when the context window is longest, skipping it accounts for a disproportionate share of the savings.

To isolate which parts of the harness drive this overhead, we ablated one component at a time on Claude (Figure 3).

![](figures/component_ablations.png)

Removing the verification gate or upfront planning alone yields the largest token savings without reducing solves. Analyzing the Claude trajectories, we found that the verification gate almost always triggered additional shell commands, but the solution file was rarely edited afterward. Stripping down to a one-sentence prompt causes older Haiku 4.5 to degrade sharply, whereas newer Haiku 5.5 still passes most checks.

## Production Harnesses: Codex and OpenCode

We attempted to test this on existing open-source harnesses such as Codex and OpenCode. We ran the native Codex CLI on Terminal-Bench 4.1, with the **full** harness being Codex as shipped, with its 18,000-character system prompt, multi-agent tools, and skills. The **bare** harness replaced the system prompt with a 220-character prompt, keeping just the loop and shell tools (Figure 4).

![](figures/native_codex.png)

There was no noticeable difference between full and bare conditions for the Codex harness, with 27% fewer tokens for the bare harness. As with our harness, nearly all of the savings (97%) were input re-read from cache. Splitting the bundle on Sol and Luna, the base instructions accounted for 68% of the token gap and the auxiliary tools for 32%. The one behavior the instructions visibly drove was batching multiple tool operations into one call.

We then ablated certain portions of the instructions from the OpenCode system prompt and saw that removing behavioral clauses, such as blocker recovery and mistake correction, still preserved correctness while lowering token usage, but removing parallel tool-calling guidance forced sequential calls and increased tokens (Figure 5). This showed us that while general behavioral instructions are redundant on newer models, cues that result in efficient tool execution remain useful.

![](figures/opencode_ablations.png)

## Mechanism: Reinforcement Learning and Internalized Harnesses

A natural explanation for these results is that reinforcement learning (RL) post-training has internalized core harness behaviors directly into the model weights. When models are trained with outcome-based and agentic RL inside executable environments, policies that inspect files before editing, read specifications, run tests, and revise failing patches earn reward more often, even when no prompt asks for those steps. Once those habits are present in the weights, external planning calls, recurring tips, and unconditional verification prompts duplicate what the model already does and add input-token cost.

Because pre-RL checkpoints of frontier models are not available, and 4B–9B open-weight models cannot solve full Terminal-Bench tasks, we constructed an 8-task local coding suite and ran the same full and bare harnesses across seven open-weight models from two eras: three pre-RL models (2024 SFT, DPO, and RLHF) and four modern RL models (2025–2026 RLVR and agentic RL). Figure 6 compares full and bare performance across both eras on the local suite.

![](figures/open_weights.png)

Pre-RL models perform about 18 percentage points worse without the harness and save almost no tokens, because unguided runs still exhaust the turn limit. In contrast, modern RL models perform approximately the same while cutting token usage by 42%. At 9B parameters, Qwen3.5 9B already reproduces the frontier pattern, matching full under bare with substantially fewer tokens and maintaining strong accuracy even under a one-sentence prompt.

## Discussion and Limitations

These results suggest that static scaffolding designed for earlier models is no longer necessary for current frontier coding agents, including the instructions and multi-agent tooling that ship with production harnesses. In general, harnesses should retain execution primitives, output truncation, and tool-efficiency cues such as parallel tool batching, while dropping upfront planning calls, recurring behavioral tips, and unconditional verification gates. When verification is still wanted, making it conditional by prompting only if the model declares completion without running a passing check after its last edit preserves a safeguard for smaller models without taxing frontier runs that already verified their work.

The main limitation of this work is that comparing open-weight models across training eras conflates RL with changes in architecture and pretraining data. A natural next step is evaluating checkpoints from the same training run immediately before and after agentic RL under both harnesses.
