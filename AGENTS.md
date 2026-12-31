# Rules for AI agents and humans — mrFOUNDRY

The project plan and decisions (ADRs) live in the private repo `mrapp-pl/mrfoundry-internal`, cloned next to this one: `../mrfoundry-internal/docs/PLAN.md` and `../mrfoundry-internal/docs/adr/`. If you cannot see it, ask a human. Do not guess.

0. **Language: English only.** Everything committed to this repo is written in English: documentation, code comments, docstrings, identifiers, `description` fields in `data/`, commit messages, PR titles and descriptions, and issues. Use American English spelling. Chat with a human may be in Polish, but anything that lands in the repo is in English. Foundry terms follow [docs/GLOSSARY.md](docs/GLOSSARY.md); its Polish column is the only exception. Polish is also allowed in the app's UI translation files (`packages/mrf-app/src/mrfoundry/app/i18n/*.ts`).
1. **Units:** SI only internally. Conversions happen only in `mrf-app` and on import/export. Names carry a unit suffix, e.g. `modulus_m`, `pour_time_s`.
2. **No magic numbers.** Every constant lives in `data/constants/*.toml` with a source (BibTeX key + page) and a validity range.
3. Do not change `packages/mrf-rules/` or `data/` without a new or changed test.
4. **Do not invent sources.** A missing source means `TODO(source)` and stopping the task with a question to a human.
5. **Rules are pure functions** on scalars: no I/O, randomness, NumPy, OCP or LLM calls. They depend only on `mrf-core`.
6. **The assistant never calculates on its own.** Every number in its answer comes from a tool call and is recorded in the log.
7. **This repo is public.** Do not commit customer CAD files, foundry data, or business plans and analyses. Plans and analyses go to `mrfoundry-internal`.
8. **Before committing** run: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -m "not slow"`.
9. Conventional Commits. One topic per PR. Golden files (`tests/golden/`) only in a separate PR and only by a human.
10. An architectural decision means a new ADR in `mrfoundry-internal/docs/adr/`.
11. A result outside a rule's validity range produces a warning, never a silent result.
12. Do not copy code from GPL-licensed projects (e.g. OpenFOAM) or text from standards and handbooks.
13. **Refinement has limits:** follow [docs/LIMITS.md](docs/LIMITS.md) before you start a fix, a study or another review round.
