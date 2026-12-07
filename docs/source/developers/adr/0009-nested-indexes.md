# ADR 0009: Every published directory gets a scoped llms.txt index

For every directory that contains included pages, sphinx-llm writes a **Nested
index** covering the pages beneath it, derived from the builder's actual output
paths rather than from document names. Each page's **Discovery link** points at
its **Covering index**, and each nested index links back to the **Root index**
in its **Optional section**. This follows llms.txt v2 scoping and lets
documentation hosted below a site's root participate. It is on by default;
`llms_txt_nested_enabled = False` disables it.

## Consequences

Under `dirhtml` every page has its own directory, and therefore its own one-page
index.
