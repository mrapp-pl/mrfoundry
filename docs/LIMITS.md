# Limits on refinement

These limits keep the work on the next step of the plan. Without them, every review and every audit finds something else to improve, and the next step never starts.

They apply to agents and humans. A human partner can lift a limit for one named task.

## When a fix may start

Start a fix only when at least one of these is true:

- The program crashes, loses data or has a security hole.
- A result is wrong by more than the acceptance limit of its milestone, the program says nothing about it, and the shape occurs in real castings.
- The program shows a result of another model, another run or older inputs as if it were current.
- The next step of the plan cannot be built without it.

Everything else is **left for later**: one line in the pull request that found it. Do not open an issue, a branch or a study for it.

## When a step is done

- A step is done when it meets its acceptance limit. Do not work on an error that is already smaller than the limit.
- Accuracy beyond the limit waits until results have been compared with a measured casting. Before that, nobody knows whether the remaining error matters.
- An invented shape can show that a method fails. It is no reason to refine a method that works on ordinary castings.

## Limits for one task

| What | Limit | At the limit |
|---|---|---|
| Independent reviews of a pull request | One, plus one check of its fixes | Merge, unless a number is wrong without a warning |
| Life of a branch before its pull request | 2 days | Open the part that works, or ask a human whether to drop the rest |
| Branches that wait for each other | 2 | Merge the first one before you start another |
| Studies and audits | Only when a human asked for that one | Report the result and stop |
| New warnings | Only when the reader would decide differently because of it | Leave it out, or replace an existing warning |

## Balance of the work

At least 40 % of the commits of each partner in the last 7 days should be `feat`. Check it before you choose the next task:

```
python3 tools/check_work_balance.py
```

When the share is below the limit, the next task is a step of the plan, not a fix, unless the program crashes, loses data or has a security hole. A changed text, a new warning or a more accurate number is not a `feat`.

### Hard stop

The merge queue enforces this balance. While the share of a partner is below 40 %, only 5 of their commits that are no `feat` may land in 24 hours. The next one is thrown out of the queue. It can go in again a day later, or after enough new function has landed. Do not put it in earlier, because every try runs the whole CI. So use the 5 places for the fixes that matter most.

- Reverts and commits of bots always pass.
- The label `limit-lifted` lets one pull request pass. An agent may set it without asking only for a fix of a crash, of lost work or data, or of a red `main`, and writes the reason in the pull request.
- In every other case a human partner must first say so for this pull request. Name that person in its text.
- Every commit counts, also one with the label.
- Do not call a fix `feat` to get past the limit.
- The tests and texts of a new function belong in its own pull request, so they cost no place.

When no step of the plan can start because it waits for a human, say so and stop. Do not fill the time with refinement.
