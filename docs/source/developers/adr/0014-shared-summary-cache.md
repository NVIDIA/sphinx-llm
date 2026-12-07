# ADR 0014: Generated summaries live in one shared cache, never in source files

Builds never modify source files. **Generated summaries** for both **llms.txt
indexes** and **Docrefs** are stored in a single, versioned, atomically written
JSON **Summary cache** under the doctree directory by default
(`llms_txt_summary_cache_path`), with keys namespaced per extension. Each entry
is identified by its **Summary hash**: the full input content and every setting
that affects the result, including the name of the API-key environment variable
but never its value, so rotating credentials or using different keys locally and
in CI does not invalidate the cache. Every build also writes
`sphinx-llm-summaries.json` recording each effective **Page summary** and its
**Summary provenance**.

## Considered Options

- **Writing summaries back into Docref directive bodies.** We don't do this
  because builds must not change authored files, and a body written by a person
  must mean an **Authored summary**.
- **Separate caches and settings for `docref` and `llms.txt`.** We don't do this
  because both produce page summaries and should share one configuration and one
  cache.
- **Including the API key in the Summary hash.** We don't do this because hashes
  would then depend on secrets and differ between developers and CI.
