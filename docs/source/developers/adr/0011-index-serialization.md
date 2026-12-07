# Generated index entries are escaped with HTML references and carry no links

Generated titles and **Page summaries** in an **llms.txt index** escape Markdown
syntax with HTML character references (such as `&#91;` and `&#95;`) rather than
backslashes, because the reference llms.txt parser does not unescape
backslashes. Intraword underscores are left alone so `snake_case` stays
readable, and link destinations are percent-encoded per URL component, all
through one serializer.

Links inside **Page summaries** are removed and their text kept: they are
relative to the summarised page and break inside an index, and the index already
links every page. Links are found with the CommonMark parser from
`markdown-it-py`, which is why it is a core dependency. An **Override source**
is never escaped or rewritten.

## Considered Options

- **Backslash escaping.** We don't do this because the reference parser does not
  round-trip it.
- **Rewriting summary links relative to the index.** We don't do this because
  the links duplicate the index itself.
- **Regular expressions for link removal.** We don't do this because Markdown
  link syntax is too irregular to handle correctly without a parser.
