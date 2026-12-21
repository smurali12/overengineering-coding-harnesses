# Independent review guide

Start with [rollouts](data/rollouts.csv) and [the codebook](data/README.md) before reading the interpretation if you want to form your own view. Keep a note of your preferred outcome, smallest meaningful difference and denominator before trying alternative summaries.

## First checks

1. Reconstruct a fractional score from [individual outcomes](data/verifier.csv). What information disappears at the official pass threshold? Should all requirements carry equal weight in a secondary analysis?
2. Build one four-arm block from the actual P and Q states. Calculate both simple effects and a difference of differences by hand. Check the cell coefficients in [matched.csv](data/matched.csv). Does swapping model change which condition is native?
3. Using [order.csv](data/order.csv), reconstruct the six cutoff counts before opening the score columns. Which tasks or configurations were observed under one controller only? What could the reduction have selected for?
4. Compare the interrupted first attempt of 0035 with the scored second attempt at the level of the [ledger](data/attempts.csv). How would a different interruption policy change the target of inference?

## Questions for critique

- **Generation.** Which result would distinguish diminishing need for a cue from simply having fewer failures left to prevent? Can both models gain the same absolute number of passes given their observed baselines?
- **Effort.** Does the interaction with effort suggest substitution, complementarity, neither or different answers by cue? Are there competing explanations involving elapsed time, the cap, cache history or task difficulty?
- **Specificity.** Does P capture only persistence? Does M24 change anything besides correction? What other instructions or tool feedback may elicit the behavior? What evidence would support a behavioral interpretation beyond scores?
- **Efficiency.** Decide whether to compare behavior at equal correctness or to trade correctness against resources. Recompute the frontier for observed tokens, no-read-weight tokens, reasoning alone and seconds. Which recommendations change? How sensitive are means to exceptional trajectories?
- **Interactions.** Remove one task at a time. Do the interaction estimates survive excluding the shard-repair criterion that failed on the newer model? If you analyze modified scoring, label it as exploratory and retain all official outcomes.
- **Replication.** Which patterns warrant publication as descriptions, which should be framed as hypotheses, and which are too fragile? Would you invest first in independent tasks, counterbalanced repeats, a different production agent, blinded behavioral coding or a model with different headroom?

## A useful review response

For each finding you would keep, qualify or reject, identify the contrast and denominator, the relevant cell IDs, an alternative explanation and a test that would distinguish it. Separate data or implementation errors from interpretation disagreements. Please include counterexamples and negative results. No account or live experiment is required.
