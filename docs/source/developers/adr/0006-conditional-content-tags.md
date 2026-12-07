# The Markdown sub-build is its own output format, and builders set the audience

The **Markdown sub-build** sets its own builder and format tags; only custom
tags are forwarded from the **Primary build**. In Markdown output,
`.. only:: html` is therefore false and `.. only:: markdown` or `not html` is
true.

Every build also has exactly one **Audience** tag, chosen by its builder: the
Markdown sub-build is `agent` and every other build, including a **Standalone
Markdown build**, is `human`. Explicit `human` or `agent` tags are normalised
away, so authors can rely on `human` meaning `not agent`.

## Considered Options

- **A custom directive for audience-specific content.** We don't do this because
  Sphinx's `only` directive already does the job with no new dependency.
- **Letting `-t human` or `-t agent` override the builder.** We don't allow this
  because both tags, or neither, could then be true.
- **Forwarding all tags from the primary build.** We don't do this because
  `not html` could then never select Markdown-only content.
