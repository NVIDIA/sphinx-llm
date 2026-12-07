# ADR 0015: Summary settings: command line, then environment, then conf.py

Every `llms_txt_summary_*` option has a matching `SPHINX_LLM_SUMMARY_*`
environment variable, and values resolve in the order `sphinx-build -D`
override, environment variable, `conf.py`, built-in default. Environment
variables outranking `conf.py` is unusual for Sphinx; it is deliberate so local
and CI builds can use different providers and models without committing them.
The API key is never a configuration value: configuration names the environment
variable that holds it (`OPENAI_API_KEY` by default), and an empty name means an
unauthenticated endpoint rather than a fallback to `OPENAI_API_KEY`.
