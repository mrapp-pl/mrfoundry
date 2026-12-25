# Gating network: nine questions for partner A

Today the program gives every ingate the same velocity. The [study](gating-network.md) calculates how
the runner changes that. It proposes three steps, and each can be the last one:

1. **Say when it matters:** the engineer enters the runner type, and the program shows how wide the runner is.
2. **Show a range:** the engineer describes the runner and its losses, and the program shows the smallest
   and the largest velocity of each ingate.
3. **Calculate the whole pour:** the velocity of each ingate at every metal level.

**My proposal in one sentence:** take step 1 now, and decide about steps 2 and 3 when there is a
source for the loss coefficients or a measured pour.

All numbers below come from fictitious systems and example coefficients. Nothing was compared with
real pours.

| | Question | Recommendation | Needed for | Source needed? |
|---|---|---|---|---|
| 1 | Is a new input worth it? | Yes, step 1 only | step 1 | No |
| 9 | Runner area on a central runner: one arm or both? | Both arms together | step 1 | Yes, or your word as an engineer |
| 2 | May the engineer enter own loss coefficients? | Yes, as a range with a warning | step 2 | None in the program, so the warning stays |
| 3 | Junction loss: a constant or a table? | A constant | step 2 | Yes, for a table |
| 4 | What if a part of the runner does not run full? | Show the result with a warning | step 2 | No |
| 5 | Does the network change only the split? | Yes, only the split | step 2 | No |
| 7 | Compare the mean or the largest velocity with the limit? | The mean, and show the largest | step 2 | Yes, the one of the limit |
| 6 | Does the network replace `mu`? | Yes, but only as a second method | step 3 | Yes, and measured pours |
| 8 | What do we measure? | The metal through each ingate | steps 2 and 3 | No, but a foundry |

## Needed for step 1

**1. Is the deviation worth a new input?**
With a runner as wide as all ingates together, the velocity of an ingate was up to 26 % off
with four ingates and up to 39 % with eight. With a runner twice as wide and four ingates it was up to 7 %.
*Recommendation:* one optional input, the runner type.
*For the engineer:* one more choice in the panel. They see when equal velocities are a poor assumption. No
calculated number changes.

**9. On a central runner, does the gating ratio mean the area of one arm or of both?**
*Recommendation:* both arms together, because the ratio also counts all ingates together.
*For the engineer:* if you say one arm, the runner is really twice as wide as the program would
show, so the result would look worse than it is.
*Source:* I know none that says it. Your answer as an engineer is enough to start, marked as your decision.

## Needed for step 2

**2. May the engineer enter own loss coefficients?**
We have no source for junctions, bends, the sprue base or filters with metal in sand.
*Recommendation:* yes, always as a range from smallest to largest, with the warning that the source is missing.
This is how `mu` works today.
*For the engineer:* a range of velocities instead of one number. Without coefficients there is no step 2.

**3. Is the loss at a junction a constant or a table?**
In reality it depends on how the flow divides. But some tables, also with negative values, allow more than one solution.
*Recommendation:* start with a constant. If tables come later, refuse one that can have several solutions.
*For the engineer:* less to enter; the range has to cover what the constant leaves out.

**4. What if a part of the runner does not run full?**
Then the equations do not hold there. In the examples this happens in unpressurized systems with
little loss at the sprue base.
*Recommendation:* show the result, name the part in a warning, and never write "within the limit" for such a result.
*For the engineer:* the warning can come often in unpressurized systems. A model with a free surface would be
a project of its own.

**5. Does the network change only how the flow divides?**
`mu` already contains all losses. If the network also set the flow, they would count twice.
*Recommendation:* only the split. Choke, pour time and total flow stay as today.
*For the engineer:* the known results do not move; only the velocities of the ingates get a range.

**7. Which velocity is compared with the limit?**
Today it is the mean over the pour. In one example (constant cross-section, all ingates at the bottom) the largest velocity
was 27 % above it.
*Recommendation:* keep the mean and show the largest next to it, until the source of the limit says which one
it means. In step 2, compare the upper end of the range.
*For the engineer:* no new warnings for systems that pass today, but the peak becomes visible.

## Needed for step 3

**6. Does the network replace `mu`?**
*Recommendation:* yes, in a second method that the engineer chooses. The method of today stays the default. The two
are never mixed, because the losses would count twice.
*For the engineer:* with the second method the choke and the pour time can differ from today's.
*Source:* needs sourced coefficients and measured pours first.

**8. What do we measure to check it?**
*Recommendation:* the metal through each ingate: let every ingate fill its own equal, separate casting, stop the
pour early and weigh the castings. The time at which metal reaches a point also contains the first filling of the
runner, which the model leaves out.
*For the engineer:* nothing, until a foundry can make such a test. Without it, steps 2 and 3 keep a warning of low
confidence.

## Your answer

"As recommended" is enough, or the numbers where you decide otherwise. For step 1 only **1 and 9** are
needed. Its calculation is ready on the branch `feat/gating-runner-type`; the panels, the report and the
assistant still have to learn the new input.
