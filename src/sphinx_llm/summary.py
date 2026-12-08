# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Shared helpers for generating summaries with an OpenAI-compatible API."""

import hashlib
import ipaddress
import os
from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlparse

from sphinx.errors import ExtensionError

from .version import __version__

DEFAULT_MODEL = ""
DEFAULT_MODEL_ENV = "OPENAI_MODEL"
DEFAULT_REASONING_EFFORT = "none"
DEFAULT_REASONING_EFFORT_ENV = "OPENAI_REASONING_EFFORT"
# Request-body fields sent by the Sphinx extensions unless
# llms_txt_summary_extra_body replaces them.
DEFAULT_EXTRA_BODY = {"reasoning_effort": DEFAULT_REASONING_EFFORT}
SYSTEM_PROMPT = "Keep responses concise and focused, avoiding unnecessary elaboration or additional context unless explicitly requested. Do not use bullet points, lists, or nested structures unless specifically asked. If a response requires further detail, prioritize the most relevant information and conclude promptly. Avoid apologies or mentions of limitations; simply deliver the most direct and straightforward answer."
DEFAULT_API_KEY_ENV = "OPENAI_API_KEY"
SUMMARY_PROMPT_VERSION = 2
SUMMARY_PROMPT = "Respond only with a concise one-sentence summary of the above."
SUMMARY_TEMPERATURE = 0


class MissingGenerationDependenciesError(ExtensionError):
    """Raised when the optional provider dependency is unavailable."""


class MalformedSummaryResponseError(ExtensionError):
    """Raised when a provider response has no usable summary."""


class InsecureEndpointError(ExtensionError):
    """Raised before credentials could be sent over insecure transport."""


def _missing_generation_dependencies(
    error: ImportError,
) -> MissingGenerationDependenciesError:
    """Return a helpful error when the optional generation extra is absent."""
    return MissingGenerationDependenciesError(
        "LLM summarization requires the optional generation dependencies. "
        "Install them with 'pip install sphinx-llm[gen]'.",
        error,
        "sphinx-llm",
    )


def summary_fingerprint(
    text: str,
    model: str,
    *,
    base_url: str = "",
    api_key_env: str = DEFAULT_API_KEY_ENV,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> str:
    """Return a stable cache key for text and every generation setting."""
    return hashlib.sha256(
        (
            f"{SUMMARY_PROMPT_VERSION}\0{model}\0{base_url}\0{api_key_env}"
            f"\0{reasoning_effort}\0{text}"
        ).encode()
    ).hexdigest()


def _extract_summary(response: object) -> str:
    """Validate and extract summary text from a chat completion response."""
    try:
        summary = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        summary = None
    if not isinstance(summary, str) or not summary.strip():
        raise MalformedSummaryResponseError(
            "The OpenAI-compatible endpoint returned a malformed or empty summary"
        )
    return summary.strip()


def _is_loopback_url(url: str) -> bool:
    """Return whether a URL targets a loopback-only hostname or address."""
    hostname = urlparse(url).hostname
    if not hostname:
        return False
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def summarize_text(
    text: str,
    model: str = DEFAULT_MODEL,
    *,
    base_url: str = "",
    api_key_env: str = DEFAULT_API_KEY_ENV,
    reasoning_effort: Optional[str] = None,
    timeout: Optional[float] = None,
    use_environment_defaults: bool = True,
    allow_insecure_auth: bool = False,
    extra_body: Optional[Mapping[str, Any]] = None,
) -> str:
    """Generate a concise summary using an OpenAI-compatible chat endpoint.

    ``extra_body`` is merged into the request body after every built-in field,
    so its keys override ``reasoning_effort`` and the default temperature.
    """
    if use_environment_defaults:
        model = model or os.environ.get(DEFAULT_MODEL_ENV, "")
    if not isinstance(model, str) or not model.strip():
        message = "No summary model is configured; pass a model"
        if use_environment_defaults:
            message += f" or set {DEFAULT_MODEL_ENV}"
        raise ExtensionError(message)

    try:
        from openai import OpenAI
    except ImportError as error:
        raise _missing_generation_dependencies(error) from error

    effective_base_url = base_url
    if use_environment_defaults:
        effective_base_url = effective_base_url or os.environ.get("OPENAI_BASE_URL", "")
    configured_api_key = os.environ.get(api_key_env) if api_key_env else None
    if (
        configured_api_key
        and urlparse(effective_base_url).scheme.lower() == "http"
        and not _is_loopback_url(effective_base_url)
        and not allow_insecure_auth
    ):
        raise InsecureEndpointError(
            "Refusing to send an API key to a non-loopback endpoint over plain HTTP; "
            "use HTTPS, a loopback URL, or explicitly set allow_insecure_auth=True"
        )
    # The OpenAI client requires a non-empty value even when the endpoint does
    # not authenticate requests.
    api_key = configured_api_key or "not-used"
    if reasoning_effort is None:
        if use_environment_defaults:
            reasoning_effort = os.environ.get(
                DEFAULT_REASONING_EFFORT_ENV, DEFAULT_REASONING_EFFORT
            )
        else:
            reasoning_effort = DEFAULT_REASONING_EFFORT

    client_options = {"api_key": api_key}
    if effective_base_url:
        client_options["base_url"] = effective_base_url
    if timeout is not None:
        client_options["timeout"] = timeout
    client = OpenAI(**client_options)
    completion_options = {
        "model": model,
        "temperature": SUMMARY_TEMPERATURE,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": text + "\n\n" + SUMMARY_PROMPT,
            },
        ],
    }
    request_body: dict[str, Any] = {}
    if reasoning_effort:
        # extra_body retains compatibility with openai 1.0, while forwarding
        # the standard field understood by newer OpenAI-compatible endpoints.
        request_body["reasoning_effort"] = reasoning_effort
    if extra_body:
        request_body.update(extra_body)
    if request_body:
        completion_options["extra_body"] = request_body
    response = client.chat.completions.create(**completion_options)
    return _extract_summary(response)


def setup(app):
    """Register configuration shared by all summary consumers."""
    app.add_config_value("llms_txt_summary_enabled", False, "env")
    app.add_config_value("llms_txt_summary_provider", "openai-compatible", "env")
    app.add_config_value("llms_txt_summary_model", "", "env")
    app.add_config_value("llms_txt_summary_base_url", "", "env")
    app.add_config_value("llms_txt_summary_api_key_env", DEFAULT_API_KEY_ENV, "env")
    app.add_config_value(
        "llms_txt_summary_extra_body", dict(DEFAULT_EXTRA_BODY), "env", types=(dict,)
    )
    app.add_config_value("llms_txt_summary_allow_insecure_auth", False, "env")
    app.add_config_value("llms_txt_summary_max_input_chars", 12_000, "env")
    app.add_config_value("llms_txt_summary_timeout", 60, "env")
    app.add_config_value("llms_txt_summary_cache_path", "", "env")

    return {
        "version": __version__,
        "parallel_read_safe": True,
        "parallel_write_safe": True,
    }
