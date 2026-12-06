# mrFOUNDRY

Tools for foundries. The first module is **Cast Design**. Given a casting model (STL/STEP), the program:

- identifies hot spots,
- proposes risers and a gating system,
- cites the source of every number,
- exports STEP solids and a report.

An AI assistant guides the conversation with the casting engineer, but all calculations are done by a deterministic rules engine.

> **Status:** early stage. Code development starts in January 2027.

Rules for working on the code, including for AI agents, are in [AGENTS.md](AGENTS.md). Foundry terminology is in [docs/GLOSSARY.md](docs/GLOSSARY.md). The command-line tool is described in [docs/cli.md](docs/cli.md), the desktop app in [docs/desktop-app.md](docs/desktop-app.md). The `.mrcast` project file format is described in [docs/mrcast-format.md](docs/mrcast-format.md).

## Development

The code is a [uv](https://docs.astral.sh/uv/) workspace (Python 3.13). The packages live in `packages/` and share the `mrfoundry` import namespace.

```sh
uv sync --all-packages
```

Run these checks before every commit (rule 8 in [AGENTS.md](AGENTS.md)); CI runs the same ones on Ubuntu and Windows, plus the import contracts:

```sh
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest -m "not slow"
uv run lint-imports
```

Tests marked `gui` are skipped when no Qt platform is available. On a headless Linux machine, set `QT_QPA_PLATFORM=offscreen` to run them.

## License

**This repository does not have a license yet.** Default copyright law applies, which means all rights are reserved. You may read the code, but you may not copy, modify or distribute it.

Until a license is chosen, we do not accept external pull requests.
