# Which instructions still help a coding agent?

**Native OpenCode Phase 2 · 117 primary runs, 9 supplementary runs · exploratory**

GPT-6.2 Sol passed all nine task–effort combinations with its native instructions and all nine when we removed five pieces of guidance together. The shorter prompt did **not** consistently reduce token consumption. With all five pieces removed, it used **16.90% more observed tokens** on average. Removing just the recovery and mistake-correction instructions gave a different result. It preserved nine passes and used **10.02% fewer observed tokens**. That saving falls to **1.38%** when cached input receives zero weight.

These are paired observations on three selected tasks. They give us a reason to study particular instructions, but little basis for recommending wholesale prompt removal.

## Why run this study?

The **Cognitive Substitution Hypothesis** asks whether more capable models can reproduce useful behaviors that older agents needed explicit guidance to perform. [Unhobbling agent harnesses](https://claude.dev/blog/unhobbling-agent-harnesses/) motivated this question. External instructions could also complement reasoning, interfere with it, or matter only on particular tasks.

Our earlier ResearchEval work compared full and bare custom harnesses. That comparison changed many things at once. We moved to an established production agent to reduce dependence on our own harness design. The native baseline and persistence-v1 study tested one paragraph at high effort. Phase 2 varies several existing instructions and three reasoning settings. All controls here are contemporary. No earlier study contributes scores.

## What changed?

We varied persistence (P) and parallel tool guidance (Q) in a four-way comparison on **both** models. P is originally absent on GPT-6 and present on GPT-6.2. The GPT-6 addition uses the exact GPT-6.2 paragraph. Q is originally present on both. Only GPT-6.2 had the specific verification, blocker recovery and mistake-correction clauses we could remove separately. We also removed the latter two together, and all five together.

OpenCode retained its Build agent, tools, native execution loop and context management. All arms used the same isolated Harbor execution backend, subscription route, unattended interaction policy and independent official scoring. Removing guidance to verify a solution still leaves the agent able to test its work. Many other instructions also remain. We cannot infer the agent's private reasoning from these changes.

The original 468-run design was reduced **after interim inspection** to conserve resources. We kept the task with the most completed checkpoints in each time band and used the first repetition. The primary set contains three tasks × three reasoning efforts × (four GPT-6 + nine GPT-6.2 configurations). Each specific combination was run once. Nine other scored runs remain separate, including all their failures.

## What did we learn?

| Question | Observed evidence | Interpretation |
|---|---|---|
| Does guidance help less on the newer model? | The parallel cue raised official success by 16.67 percentage points on GPT-6 and 5.56 on GPT-6.2. Persistence changed success by −5.56 points on each. | Mixed. Only the parallel comparison points toward diminishing benefit on binary correctness. GPT-6.2 had little room to improve. |
| Does higher reasoning effort replace guidance? | On GPT-6 the parallel cue changed success by −16.67 points at low effort and +66.67 at high. Persistence moved in the opposite direction. | The first pattern is compatible with complementarity, the second with substitution or interference. Neither supports a uniform rule. |
| Can guidance interfere? | GPT-6 persistence raised mean fractional correctness by 4.44 points but produced one fewer complete pass across 18 runs per state. It also added about 749,000 observed tokens per run. | The answer depends on the outcome. Additional work may buy partial progress without completing the task. |
| Does the task matter? | GPT-6.2 passed 78/81 primary runs. All three failures missed one particular shard-repair check. In the separate cipher block it passed 0/9. | Sensitivity to the task mix is substantial. The cipher block covers only one model and effort. |

The first three rows average matched contrasts, holding the other cue balanced. A percentage point is an absolute difference in rates. Official success requires the complete task. Fractional correctness is the share of verifier checks passed within each rollout.

![Task-specific effects and their means for both shared instructions](figures/01-generation.png)

Each colored marker averages one task across efforts and both backgrounds of the other cue. Diamonds average the three tasks. Positive values favor guidance. The positions are effect estimates, not confidence limits.

**The main caution is saturation.** Both 9/9 comparisons can hide differences on harder tasks. GPT-6 passed 5/36 primary runs, leaving a different floor problem. The arm sets differ, so 5/36 versus 78/81 is descriptive only. Cached reads account for 95.40% of primary observed tokens. No run has a complete dispatch-level token total. Token counts do not measure hardware work, cost or allowance depletion.

## Independent review

1. Read [results and figures](results.md) for effect sizes, counterexamples and denominators.
2. Check [methods](methodology.md) for exact edits, controls, selection and operational changes.
3. Start with [rollouts](data/rollouts.csv), [verifier checks](data/verifier.csv) and the [data dictionary](data/README.md). The [review guide](review-guide.md) suggests independent challenges.
4. Run the following from this directory with Python 3.12. Only dependency installation requires package access. No OpenCode checkout, account, Docker daemon or inference is needed.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
sh scripts/reproduce.sh
```

The script tests the study, regenerates analysis tables and PNG/PDF figures in a temporary directory and compares them with this package. Pass an empty output directory to keep a copy. The normalized records allow independent reanalysis. Raw transcripts, task solutions, credentials and container artifacts are deliberately excluded.
