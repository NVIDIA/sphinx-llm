# ADR 0012: Generation uses OpenAI-compatible endpoints via an optional extra

The only generation backend is the OpenAI Python client talking to an
OpenAI-compatible chat-completions endpoint, which covers OpenAI, NVIDIA NIM,
Ollama, vLLM and similar servers. There is no built-in **Summary model**: it
must be configured explicitly, and models are never downloaded automatically.
The client is installed only with the `gen` extra, so the default installation
for **Markdown versions** and **llms.txt indexes** has no LLM dependencies.

## Considered Options

- **Provider-specific SDKs or a framework such as LangChain.** We don't do this
  because they add dependencies and code without reaching more providers.
- **Detecting local LLM command-line tools.** We don't do this because finding a
  tool on `PATH` must never enable generation implicitly.

## Consequences

Configuration uses `OPENAI_*` environment-variable names even for providers
other than OpenAI.
