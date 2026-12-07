# ADR 0001: The Markdown sub-build runs as a separate, parallel Sphinx process

`sphinx_llm.txt` produces Markdown by running a **Markdown sub-build**: a second
`sphinx-build` process, started when the **Primary build** starts and merged
into its output when it finishes. A separate process lets the two builds
overlap, so total build time is roughly the slower of the two rather than their
sum. `llms_txt_build_parallel = False` runs the sub-build after the primary
build instead, and a failing primary build terminates the sub-build rather than
leaving it running.

## Considered Options

- **A second in-process Sphinx application.** We don't do this because two
  applications in one process make extensions emit warnings, and it cannot
  overlap with the primary build.
- **Converting the built HTML to Markdown.** We don't do this because it loses
  Sphinx's document structure and produces poorer Markdown.
- **Publishing reStructuredText sources.** We don't do this because they are not
  Markdown and don't reflect rendered content.

## Consequences

The sub-build re-evaluates `conf.py` independently, so command-line overrides,
the configuration directory and custom tags must be forwarded to it explicitly.
Its warnings are written to its own log and must be relayed to the primary build
(see ADR 0005).
