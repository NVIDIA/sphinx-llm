# ADR 0013: Generation is opt-in, authored summaries win, failures stop builds

**Generated summaries** are produced only when `llms_txt_summary_enabled` is
set, so page content is sent to a third party only by explicit choice. A page's
effective **Page summary** is the first available of: an **Authored summary** (a
non-empty **Docref** body or the page's `html_meta` description), a valid cached
or newly **Generated summary**, and a **Fallback summary**. Authored summaries
never trigger a provider call. When generation is enabled, a provider failure
stops the build instead of silently using the fallback, so CI never publishes
degraded summaries unnoticed.

## Considered Options

- **Enabling generation when dependencies or credentials are present.** We don't
  do this because content must not leave the build without an explicit opt-in.
- **Falling back silently on provider errors.** We don't do this because it
  hides broken configuration and publishes lower-quality output.
