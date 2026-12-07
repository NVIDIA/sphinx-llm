# ADR 0005: Unknown nodes are preserved as source and their warnings relayed

When the Markdown renderer meets an **Unknown node**, sphinx-llm writes the
node's reStructuredText source into the **Markdown version** (inline code or an
`rst` code block) rather than dropping it, because losing content is worse for
LLM readers than seeing raw markup. This is on by default and controlled by
`llms_txt_preserve_unknown_nodes`.

The **Markdown sub-build**'s unknown-node warnings are relayed from its log into
the **Primary build**, so warnings-as-errors builds still fail.
`llms_txt_suppress_unknown_node_warnings` silences those warnings only; it never
changes the output.

## Considered Options

- **Dropping unknown nodes with a warning.** We don't do this because it
  silently removes content that agents need.

## Consequences

Relaying warnings depends on the exact wording of the upstream warning message.
