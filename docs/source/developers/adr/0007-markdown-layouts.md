# Markdown versions follow the llms.txt v2 layouts with one canonical version

`llms_txt_suffix_mode` selects the **Layouts** a site publishes: `append`
(`page.html.md`, plus `page.md` for non-root `dirhtml` pages), `replace`
(`page.md`, `page/index.md`), or `auto`, the default, which publishes both so
agents find Markdown at whichever URL form they try. Every page has exactly one
**Canonical Markdown version**: the append path for `append` and `auto`, and the
replace path for `replace`. `llms.txt`, `llms-full.txt`, HTML alternate links
and rewritten links all point at it, so extra copies never become duplicate
entries. The values `file-suffix`, `url-suffix` and `both` remain supported with
their existing behaviour and a deprecation warning.

## Consequences

Under `dirhtml` a page is published as three near-identical files. The default
determines the public Markdown URLs of every site that uses sphinx-llm.
