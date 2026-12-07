# ADR 0004: Sequential sub-builds reuse the primary doctree cache by default

When the **Markdown sub-build** runs after the **Primary build**, it reads the
primary build's doctree cache instead of parsing every source again, because
parsing twice roughly doubles build time. A parallel sub-build always uses its
own isolated cache. `llms_txt_reuse_doctrees = False` opts out for projects
whose extensions change documents per builder while they are read.

## Considered Options

- **Always isolating the sub-build's cache.** We don't do this by default
  because it is much slower for every project. Extensions should not do
  output-specific work while documents are read; the opt-out exists for those
  that do.
