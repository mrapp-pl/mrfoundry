## What changes

<!-- One topic per PR (AGENTS.md rule 9). -->

## Step of the plan

<!-- The step this belongs to, or which reason of docs/LIMITS.md allows the fix. -->

## How it was tested

<!-- Paste the output of the AGENTS.md rule 8 commands:
uv run ruff check, uv run ruff format --check, uv run mypy, uv run pytest -m "not slow" -->

## Source of formulas and constants

<!-- Author, edition, page for every new formula or constant, or "none". Never invent a source (AGENTS.md rule 4). -->

## Checklist

- [ ] Numeric path touched (`mrf-rules`, `mrf-analysis`, `data/`, `tests/golden/`): needs the review that `.github/CODEOWNERS` describes before merge
- [ ] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: both partners agreed
- [ ] Architectural decision: new ADR in `mrfoundry-internal`

## Left for later

<!-- One line for each thing you noticed and did not do (docs/LIMITS.md), or "nothing". -->

## Written by

<!-- Human, or which agent (e.g. Claude, for partner B). -->
