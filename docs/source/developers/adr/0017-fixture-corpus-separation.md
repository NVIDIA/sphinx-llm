# ADR 0017: Test documentation is kept separate from the public site

Integration tests build the **Integration fixture corpus** in
`src/sphinx_llm/tests/fixtures/integration_docs/` with its own unthemed
configuration. The **Primary site** in `docs/source/` uses `nvidia-sphinx-theme`
from the `docs` dependency group, which needs a newer Python and Sphinx than the
library supports (see ADR 0016). Keeping them apart stops the site's
requirements from constraining compatibility testing.

## Consequences

A `docs` package extra (MyST for users' sources) and a `docs` dependency group
(this project's site) both exist, with different contents.
