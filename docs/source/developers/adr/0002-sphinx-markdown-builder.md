# ADR 0002: Markdown rendering builds on sphinx-markdown-builder

We render Markdown with `sphinx-markdown-builder` rather than maintaining our
own docutils-to-Markdown translator. sphinx-llm extends it as a private
`llms-markdown` builder that is registered only inside the **Markdown
sub-build**, so users cannot select it directly. Rendering gaps are fixed
upstream where possible.

## Considered Options

- **Our own translator.** We don't do this because it would duplicate a large,
  well-maintained upstream project for little benefit.

## Consequences

The private builder relies on upstream internals such as URL and reference hooks
and the translator class. Upgrading `sphinx-markdown-builder` is a compatibility
risk and needs the full test matrix.
