# sphinx-llm glossary

Sphinx extensions that make documentation consumable by LLMs and agents, and
that use LLMs to generate static documentation content at build time.

## Language

### Extension families

**Consumption extension**:
The extension (`sphinx_llm.txt`) that publishes **Markdown versions** and
**llms.txt indexes** alongside a site's normal output.
_Avoid_: llms.txt extension (when meaning the whole extension)

**Generation extension**:
An extension that calls an LLM during the build to produce static content, such
as `sphinx_llm.docref`.
_Avoid_: AI extension, dynamic generation

### Builds

**Primary build**:
The user's own Sphinx build, usually HTML, that sphinx-llm attaches to.
_Avoid_: main build, parent build, HTML build (the builder may be `dirhtml`)

**Markdown sub-build**:
The secondary Sphinx build, run on behalf of a **Primary build**, that produces
the Markdown from which **Markdown versions** and indexes are made.
_Avoid_: markdown build, child build, nested app, md build

**Standalone Markdown build**:
A user's own `markdown` builder run, unrelated to any **Primary build**.
_Avoid_: confusing it with the **Markdown sub-build**

**Audience**:
Who a build's output is for: **agent** for the **Markdown sub-build** and
**human** for every other build. Exactly one applies to each build.
_Avoid_: reader, target, mode

### Published output

**Markdown version**:
The Markdown rendition of one documentation page, published alongside its HTML.
_Avoid_: .html.md file, page markdown, markdown twin, sidecar, md copy

**Layout**:
One way of placing a **Markdown version** next to its HTML page: **Append**
(`page.html.md`), **Append-no-slash** (`page.md` for a `dirhtml` page) or
**Replace** (`page.md`, `page/index.md`).
_Avoid_: suffix, format, file-suffix, url-suffix

**Suffix mode**:
The configured choice of which **Layouts** a site publishes.

**Canonical Markdown version**:
The single **Markdown version** of a page that every reference to that page
points at, whatever other **Layouts** are also published.
_Avoid_: primary target, primary layout, main path

**Owned path**:
An output path that the current configuration tells sphinx-llm to generate, and
therefore to overwrite.
_Avoid_: managed file, generated file (for files left by earlier builds)

**Link token**:
A placeholder for an internal link in generated Markdown, replaced by a URL that
is correct for each output location.
_Avoid_: link marker, placeholder URL

**Unknown node**:
A piece of document content that the Markdown renderer cannot translate, carried
through as its reStructuredText source.
_Avoid_: unsupported element, unhandled node

**Project version**:
The release version of the documented project, as opposed to a **Markdown
version** of a page.
_Avoid_: version (on its own)

### Indexes

**llms.txt index**:
A Markdown file following the llms.txt standard that lists pages, each with a
**Page summary**, for agents to read before fetching pages.
_Avoid_: sitemap, llms.txt sitemap, TOC

**Root index**:
The **llms.txt index** at the top of the site, covering every included page.
_Avoid_: top-level llms.txt, main llms.txt

**Nested index**:
An **llms.txt index** in a subdirectory, covering only the pages beneath it.
_Avoid_: sub-index, scoped llms.txt, section index

**Covering index**:
For a given page, the deepest **llms.txt index** that includes it, and the one
that page advertises.
_Avoid_: most-specific index, page index

**Discovery link**:
The link from an HTML page to its **Covering index** and **Canonical Markdown
version**, so agents can find the Markdown without guessing.
_Avoid_: describedby link, discovery metadata

**Full-text file**:
The optional, non-standard `llms-full.txt` that concatenates the Markdown of
every included page.
_Avoid_: llms-full, full llms.txt

**Optional section**:
The part of an **llms.txt index** that lists secondary resources an agent may
skip.

**Project description**:
The one-line summary of the whole project shown at the top of the **Root
index**.
_Avoid_: site description, tagline

**Details**:
Authored introductory Markdown shown after the **Project description** in an
**llms.txt index**.
_Avoid_: intro, preamble

**Excluded document**:
A page left out of **llms.txt indexes** and the **Full-text file** while still
having a **Markdown version**.
_Avoid_: hidden page, ignored page

**Override source**:
An authored document that replaces the generated **Root index**.
_Avoid_: custom llms.txt, llms.txt template

### Summaries

**Page summary**:
A short description of one page, shown in **llms.txt indexes** and **Docrefs**.
_Avoid_: page description, blurb, abstract

**Authored summary**:
A **Page summary** written by a person, either as the page's own description
metadata or as a **Docref** body. It always takes precedence.
_Avoid_: manual override, html_meta description

**Generated summary**:
A **Page summary** written by an LLM during the build.
_Avoid_: AI summary, LLM description

**Fallback summary**:
A **Page summary** derived from the page's own text, used when no **Authored
summary** or **Generated summary** is available.
_Avoid_: heuristic description, content-based description

**Summary cache**:
The persistent store of **Generated summaries**, shared by every **Generation
extension**, that lets unchanged pages skip regeneration.
_Avoid_: build cache, docref cache

**Summary hash**:
The identity of a **Generated summary**: its input content plus every setting
that affects the result, never including a credential. The deprecated `docref`
`:hash:` option is a legacy value, not a **Summary hash**.
_Avoid_: fingerprint, cache key

**Summary provenance**:
Where a page's effective **Page summary** came from (authored, generated or
fallback) and which settings produced it.
_Avoid_: origin, source (ambiguous with source files)

**Summary model**:
The LLM chosen to write **Generated summaries**.
_Avoid_: model (on its own), LLM (ambiguous with llms.txt)

### docref

**Docref**:
An in-page reference to another page that shows that page's title and **Page
summary** as a callout.
_Avoid_: doc reference, summary directive, summary box

**Visit link**:
The link at the end of a **Docref** that takes the reader to the referenced
page.
_Avoid_: read-more link

**Title prefix**:
The text before the referenced page's title in a **Docref** heading, such as
"See also:".

### Development

**Integration fixture corpus**:
The unthemed documentation project that the test suite builds to check real
output.
_Avoid_: test docs, docs fixture (when meaning the public site)

**Primary site**:
sphinx-llm's own public documentation.
_Avoid_: docs (ambiguous with the **Integration fixture corpus**)

**Downstream build**:
A CI build of another real project's documentation with sphinx-llm enabled, to
catch integration regressions.
