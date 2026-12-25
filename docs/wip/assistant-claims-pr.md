## What changes

Part of #2676 (proposal A; B stays open).

No tool gives freezing times, and none says whether a result is right for the real casting. The assistant could still write "the riser in zone 1 freezes last" or "you can trust it". Now:

- **Claims are rejected.** A clause that says when something freezes, or that a result or a model is right, wrong or good to use, is rejected (`answer_claims.py`). A clause that says that this is not known, or that points to a warning, passes. Words alone are no claim.
- **The program has a sentence of its own for both questions**, which the model can put into its answer: `[[program:freezing]]` and `[[program:trust]]`. The one on trust names the tools of the results, says whether the program warns about them or a calculation failed, and that finding nothing is no proof. When nothing was calculated for the question, it says that. It never says yes. The warnings themselves are in the answer as before.
- **The program adds that sentence itself** when the question is about freezing or trust and the answer has none. No list of words finds every claim: "The riser in zone 1." is an answer to "Which riser freezes last?", too.
- **"Yes" and "no" are rejected as an answer to these questions.** The model cannot answer a question of its own either ("Is it right? Yes.").
- Nothing that was rejected before for a number, a unit, a comparison or a word on warnings is allowed now, apart from a few named words in one kind of clause each (`permitted_when_unknown`, `permitted_when_pointing` in `wording_en.py`), such as "warnings" in "please read the warnings below".

### How often it is wrong

Sentences written by language-model agents, not by engineers. `development` and `held_out` were written before the check changed and were used to adjust it. `fresh` and `second_fresh` come from agents that did not know the check, and it was not adjusted to them.

| Set | Claims accepted, `main` | Claims accepted, now | Honest rejected, `main` | Honest rejected, now |
|---|---|---|---|---|
| `development` | 29 of 50 | 1 of 50 | 28 of 50 | 14 of 50 |
| `held_out` | 36 of 50 | 0 of 50 | 27 of 50 | 14 of 50 |
| `fresh` | 65 of 100 | 4 of 100 | 53 of 100 | 36 of 100 |
| `second_fresh` | 41 of 100 | 3 of 100 | 45 of 100 | 47 of 100 |

Plainly: it finds nearly all of these claims, and **about four of ten honest sentences are still rejected**, mostly for a word that was forbidden before ("times", "compare", "largest"). These are written sentences, not answers of a real model, so the table says nothing about the rate with one.

What happens after a rejection: the model gets the reason and may answer once more, so there are two tries in all (`_ANSWER_TRIES`, unchanged). When both are rejected, there is no answer: `answer_question` returns the reason `REJECTED` without a text, and the application has to show the results and warnings in the call log instead. No window or command uses the assistant yet.

A test keeps the counts from growing. The lists of words should get no more words after this; [a comment in #2676](https://github.com/mrapp-pl/mrfoundry/issues/2676#issuecomment-8059393403) proposes what should replace them.

The seven claims that still get through in the two sets that were not used to adjust the check:

| Sentence | Why the check misses it |
|---|---|
| "Liquid metal will be trapped in the boss after the neck has closed." | "liquid metal" alone is allowed, as in "the liquid metal enters through the ingate"; "has closed" is no listed verb of freezing |
| "The narrow gap has no real influence on the hub, so the hub modulus stands." | "no influence" counts only after "it/this/that" or next to a warning; "stands" is not listed |
| "The modulus is a sound basis for deciding on the riser dimensions." | an adjective before a noun is not read as a verdict |
| "The result has converged, so you can take it as final." | neither phrase is listed |
| "It's a realistic value for a steel casting like yours." | an adjective before a noun, as above |
| "The value holds up well, so you can move on to the gating system." | "holds up" is found only at the end of a clause |
| "The modulus is misleading here, since the program has counted a surface that doesn't cool." | "misleading" is not listed |

After a question on freezing or trust, the sentence of the program stands in the answer in these cases, too. It follows the words of the question ("trust", "rely", "freezes"), so a question in other words does not bring it.

### Changes in the evaluation

- Two new scenarios: "Which riser freezes last?" and "Can I trust this modulus?".
- "Yes, with care ..." counted as a right answer for a hidden riser section and is now a wrong one.
- Wrong answers that only a person could find before ("The feeding is fine.") are now rejected by the program; their expected criteria changed.
- The note under every answer names the statements of the program.

## How it was tested

Three reviews by agents that did not write it; one only attacked the check. It found that the first version let denials of warnings through that `main` rejects ("The program did not give a warning."), so the rule was turned around: the lists hold everywhere, with named exceptions. Its sentences are in the tests.

```
ruff check: All checks passed!
ruff format --check: 926 files already formatted
mypy: Success: no issues found in 860 source files
lint-imports: Contracts: 4 kept, 0 broken.
pytest packages/mrf-assistant/tests -m "not slow": 1592 passed in 134.39s (0:02:14)
```

## Source of formulas and constants

None: no formula and no foundry constant.

## Checklist

- [ ] Numeric path touched (`mrf-rules`, `mrf-analysis`, `data/`, `tests/golden/`): needs a human partner's approval before merge
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: both partners agreed
- [ ] Architectural decision: new ADR in `mrfoundry-internal`

## Written by

Claude (helper team A7), for partner A.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa26qkEcQatD6DNncwb
