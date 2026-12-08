# AGENTS.md

This file provides guidance to coding agents working with code in this
repository.

## Project Overview

`sphinx-llm` is a collection of Sphinx extensions for working with LLMs. It
serves two purposes:

1. **Enabling LLMs to consume documentation** - Generates `llms.txt`,
   `llms-full.txt`, and per-page markdown files following the
   [llms.txt](https://llmstxt.org/) standard
2. **Leveraging LLMs to generate content** - Uses LLMs to generate static
   content during builds (e.g., the `docref` directive for page summaries)

## Skills

Read the matching skill before starting these tasks:

- Resolving a GitHub issue: `.agents/skills/resolve-issue/SKILL.md`
- Opening or updating a pull request: `.agents/skills/making-a-pr/SKILL.md`

## Development Commands

Prefer using Git worktrees for development.

### Setup

```bash
# Install dependencies with uv (recommended)
uv sync --dev --extra gen
```

### Testing

```bash
# Run all tests
uv run pytest src/sphinx_llm/tests/

# Run tests with coverage
uv run pytest src/sphinx_llm/tests/ --cov=sphinx_llm --cov-report=xml

# Run tests against a specific Sphinx version
uv run --with "sphinx>=7,<8" pytest src/sphinx_llm/tests/
```

### Linting and Formatting

```bash
# Ensure pre-commit hooks are installed
uv run pre-commit install

# Run ruff linter with auto-fix
uv run pre-commit run ruff --all-files

# Run ruff formatter
uv run pre-commit run ruff-format --all-files

# Run all pre-commit hooks (includes ruff, prettier, markdownlint, codespell,
# license headers)
uv run pre-commit run --all-files
```

### Building Documentation

```bash
# Build the primary site (Python >=3.10)
uv run --dev --group docs sphinx-autobuild docs/source docs/build/html

# Build docs once
uv run --group docs sphinx-build docs/source docs/build/html
```

## Architecture

- `src/sphinx_llm/txt.py`: the `sphinx_llm.txt` extension. Runs the Markdown
  sub-build and publishes Markdown versions and llms.txt indexes.
- `src/sphinx_llm/markdown_builder.py`: the private `llms-markdown` builder used
  inside the Markdown sub-build.
- `src/sphinx_llm/extract_prose.py`: extracts link-free prose for page summaries.
- `src/sphinx_llm/summary.py`: shared page-summary generation, configuration
  and cache.
- `src/sphinx_llm/docref.py`: the `sphinx_llm.docref` extension and directive.

The reasons behind the design are recorded as architecture decision records in
`docs/source/developers/adr/`.

## Domain Model

- Read `GLOSSARY.md` and use its terms in code comments, documentation, issues
  and pull requests. Don't use the words listed under _Avoid_.
- Read the relevant ADRs in `docs/source/developers/adr/` before changing
  behaviour they cover, and keep changes consistent with them.
- Propose a new ADR only for a decision that is hard to reverse, surprising
  without context, and the result of a real trade-off.
- When a decision changes, add a new ADR for the new decision, describe the old
  approach under its Considered Options, and delete the old ADR. Never reuse ADR
  numbers.
- Update `GLOSSARY.md` when a term is added, renamed or redefined. Keep it free
  of implementation details and relative links; the docs include it through the
  `docs/source/developers/glossary.md` symlink.

## Test Structure

Tests live in `src/sphinx_llm/tests/` (not a separate `tests/` directory).
Tests build `src/sphinx_llm/tests/fixtures/integration_docs/` into temporary
directories with different builders and parallel settings. Keep that corpus and
its unthemed configuration independent of the primary site in `docs/source/`.
The opt-in `docs` dependency group is for the primary site, not compatibility
tests; its theme has a higher Python/Sphinx floor than the library.

Key test fixture: `sphinx_build` - parametrized fixture that tests both `html`
and `dirhtml` builders with parallel and sequential markdown building.

When adding or changing tests, reuse or extend shared fixtures in
`src/sphinx_llm/tests/conftest.py` before duplicating setup. Share project/build
mechanics, provider stubs, and cleanup where the duplication removed outweighs
the added indirection; keep scenario-specific configuration and assertions in each
test. For documentation build coverage, prefer adding examples to the fixture
docs in `src/sphinx_llm/tests/fixtures/integration_docs/` and asserting against
their built output over inlining documentation source within tests.
Prefer lightweight fixtures for unit tests and real builds for integration tests.

## Documentation Guidelines

Treat the configuration options table as the canonical documentation for each
setting's name, purpose, type, default value, and basic behavior, including
enable/disable behavior when applicable.

When adding or changing a configuration option:

- Update its entry in the configuration table.
- Keep the option's name, purpose, type, default value, and basic behavior in the
  table as their single source of truth.
- Add prose outside the table only when it provides distinct information that
  does not fit concisely in the table, such as a workflow, an interaction between
  multiple settings, migration guidance, or a substantial usage example.
- When additional prose is necessary, refer readers to the configuration table
  instead of restating the option's description or default value.

Before submitting a documentation change, compare all newly added prose against
the configuration table and remove duplicated explanations.

## Commit Requirements

All commits by contributors who are not employed by NVIDIA must be signed off
using `git commit -s` (Developer Certificate of Origin).

Pre-commit hooks must be installed. They enforce:

- Ruff formatting and linting
- License header in all `.py` files (using `LICENSE_HEADER` file)
- Prettier for YAML
- Markdownlint for Markdown
- Codespell for spelling

## Version Management

Uses `hatch-vcs` for version management from git tags. Version is generated at
build time into `src/sphinx_llm/_version.py`.
