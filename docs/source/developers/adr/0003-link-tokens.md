# ADR 0003: Internal links are resolved at publish time through link tokens

A page's Markdown is written to several paths at different depths (see ADR 0007)
and concatenated into root-level files, so no single relative URL chosen at
render time is correct everywhere. The private Markdown builder therefore emits
a **Link token** for every internal reference, together with a sidecar file that
maps each token to its target document and anchor. When publishing, sphinx-llm
replaces each token with the URL that is correct for that output location: a
relative path, or an absolute URL under `markdown_http_base`.

## Considered Options

- **Rewriting relative links in the rendered Markdown.** We don't do this
  because pattern-based rewriting also changes authored Markdown and code
  samples.
- **Matching any `sphinx-llm:` string.** We don't do this because it can collide
  with user content; only exact, known tokens are replaced.
