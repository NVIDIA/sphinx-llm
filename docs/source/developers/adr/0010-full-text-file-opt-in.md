# ADR 0010: The full-text file is an opt-in, non-standard convenience

llms.txt v2 expects agents to read a small index and fetch the pages they need,
and `llms-full.txt` is not part of it. sphinx-llm therefore generates the
**Full-text file** only when `llms_txt_full_build = True`, and lists it in the
**Root index**'s **Optional section** only when the current build produced it.

## Considered Options

- **Generating it by default.** We don't do this because it encourages agents to
  load whole sites into context and is not part of the standard.
- **Removing it.** We don't do this because some consumers still find a single
  file useful.
