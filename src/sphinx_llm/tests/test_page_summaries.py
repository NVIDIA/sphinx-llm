# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Acceptance tests for generated llms.txt page summaries."""

import hashlib
import json
import sys
import traceback
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import docutils.nodes
import pytest
from httpx import Request
from openai import APIConnectionError
from sphinx.errors import ExtensionError

from sphinx_llm.tests.helpers import HTML_META_PAGE as _HTML_META_PAGE
from sphinx_llm.tests.helpers import (
    get_html_meta_description as _get_html_meta_description,
)
from sphinx_llm.txt import MarkdownGenerator


def test_summary_configuration_precedence(summary_generator, monkeypatch, tmp_path):
    """Command-line overrides beat environment, then conf.py, then defaults."""
    generator, _ = summary_generator(
        tmp_path,
        llms_txt_summary_model="conf-model",
        llms_txt_summary_timeout=20,
        llms_txt_summary_allow_insecure_auth=False,
    )
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_MODEL", "env-model")
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_TIMEOUT", "30")
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_ALLOW_INSECURE_AUTH", "true")

    options = generator._get_summary_options()
    assert options.model == "env-model"
    assert options.timeout == 30
    assert options.allow_insecure_auth is True

    generator.app.config.overrides = {
        "llms_txt_summary_model": "cli-model",
        "llms_txt_summary_timeout": "40",
        "llms_txt_summary_allow_insecure_auth": "false",
    }
    generator.app.config.llms_txt_summary_model = "cli-model"
    generator.app.config.llms_txt_summary_timeout = 40
    generator.app.config.llms_txt_summary_allow_insecure_auth = False
    options = generator._get_summary_options()
    assert options.model == "cli-model"
    assert options.timeout == 40
    assert options.allow_insecure_auth is False


def test_sphinx_command_line_override_and_built_in_defaults(
    build_example_docs, monkeypatch
):
    """A real Sphinx ``-D`` value wins over env and defaults remain exact."""
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_MODEL", "env-model")
    build = build_example_docs(
        "html",
        {
            "llms_txt_summary_enabled": False,
            "llms_txt_summary_model": "cli-model",
        },
    )
    app, _, _ = build
    options = MarkdownGenerator(app)._get_summary_options()

    assert options.enabled is False
    assert options.provider == "openai-compatible"
    assert options.model == "cli-model"
    assert options.base_url == ""
    assert options.api_key_env == "OPENAI_API_KEY"
    assert options.allow_insecure_auth is False
    assert options.max_input_chars == 12_000
    assert options.timeout == 60
    assert options.cache_path == ""
    assert options.extra_body == {"reasoning_effort": "none"}


@pytest.mark.parametrize("blank", ["", "  "])
def test_blank_extra_body_environment_is_unset(
    summary_generator, monkeypatch, tmp_path, blank
):
    """A blank environment variable falls back to conf.py, then the default."""
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_EXTRA_BODY", blank)
    generator, _ = summary_generator(
        tmp_path, llms_txt_summary_extra_body={"reasoning_effort": "low"}
    )
    assert generator._get_summary_options().extra_body == {"reasoning_effort": "low"}

    generator, _ = summary_generator(tmp_path / "default")
    assert generator._get_summary_options().extra_body == {"reasoning_effort": "none"}


@pytest.mark.parametrize(
    ("env_name", "value"),
    [
        ("SPHINX_LLM_SUMMARY_ENABLED", "maybe"),
        ("SPHINX_LLM_SUMMARY_ALLOW_INSECURE_AUTH", "maybe"),
        ("SPHINX_LLM_SUMMARY_MAX_INPUT_CHARS", "-1"),
        ("SPHINX_LLM_SUMMARY_MAX_INPUT_CHARS", "0"),
        ("SPHINX_LLM_SUMMARY_EXTRA_BODY", "not json"),
        ("SPHINX_LLM_SUMMARY_EXTRA_BODY", '["reasoning_effort", "high"]'),
    ],
)
def test_invalid_summary_environment_values_raise(
    summary_generator, monkeypatch, tmp_path, env_name, value
):
    """Invalid environment configuration fails clearly when generation is used."""
    generator, _ = summary_generator(tmp_path)
    monkeypatch.setenv(env_name, value)
    with pytest.raises(ExtensionError, match="SPHINX_LLM_SUMMARY"):
        generator._get_summary_options()


def test_disabled_summary_path_does_not_call_provider(summary_generator, tmp_path):
    """Default-disabled descriptions use the plain-text Markdown fallback."""
    generator, markdown_file = summary_generator(
        tmp_path, llms_txt_summary_enabled=False
    )
    with patch.object(generator, "generate_page_summary") as generate:
        assert generator.get_page_description(markdown_file) == (
            "Complete Markdown contents."
        )
    generate.assert_not_called()


def test_html_meta_precedence_and_whitespace_fallback(summary_generator, tmp_path):
    """Non-empty authored metadata wins, while whitespace-only metadata does not."""
    generator, markdown_file = summary_generator(tmp_path)
    meta = docutils.nodes.Element()
    meta["name"] = "description"
    meta["content"] = "  Authored description.  "
    generator.app.env.get_doctree = lambda _: SimpleNamespace(traverse=lambda _: [meta])
    with patch.object(generator, "generate_page_summary") as generate:
        assert generator.get_page_description(markdown_file) == "Authored description."
    generate.assert_not_called()

    meta["content"] = "  \n "
    with patch.object(
        generator, "generate_page_summary", return_value="Generated description."
    ) as generate:
        assert generator.get_page_description(markdown_file) == "Generated description."
    generate.assert_called_once_with("page", markdown_file)


def test_summary_uses_bounded_markdown_and_complete_fingerprint(
    summary_generator, monkeypatch, tmp_path, caplog
):
    """Only a prefix is sent, but changes beyond it invalidate the page cache."""
    monkeypatch.setenv("TEST_API_KEY", "top-secret")
    generator, markdown_file = summary_generator(
        tmp_path, llms_txt_summary_max_input_chars=12
    )
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=[" First\nsummary. ", "Second summary."],
    ) as summarize:
        assert generator.get_page_description(markdown_file) == "First summary."
        markdown_file.write_text(
            "# Page\n\nComplete **Markdown** contents changed after prefix.",
            encoding="utf-8",
        )
        assert generator.get_page_description(markdown_file) == "Second summary."

    assert summarize.call_count == 2
    assert all(call.args[0] == "# Page\n\nComp" for call in summarize.call_args_list)
    cache_text = generator._summary_cache_path.read_text(encoding="utf-8")
    assert "top-secret" not in cache_text
    assert all(
        "top-secret" not in str(value) for value in vars(generator.app.config).values()
    )
    assert "top-secret" not in caplog.text


@pytest.mark.parametrize(
    ("setting", "changed"),
    [
        ("llms_txt_summary_provider", "other-provider"),
        ("llms_txt_summary_model", "other-model"),
        ("llms_txt_summary_base_url", "https://other.example/v1"),
        ("llms_txt_summary_max_input_chars", 100),
        ("llms_txt_summary_timeout", 15),
        ("llms_txt_summary_allow_insecure_auth", True),
        ("llms_txt_summary_extra_body", {"reasoning_effort": "high"}),
        ("llms_txt_summary_extra_body", {}),
    ],
)
def test_generation_setting_changes_invalidate_cache(
    summary_generator, monkeypatch, tmp_path, setting, changed
):
    """Every generation parameter participates in the page fingerprint."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=["First summary.", "Second summary."],
    ) as summarize:
        assert generator.get_page_description(markdown_file) == "First summary."
        setattr(generator.app.config, setting, changed)
        if setting == "llms_txt_summary_provider":
            with pytest.raises(ExtensionError, match="provider"):
                generator.get_page_description(markdown_file)
            return
        assert generator.get_page_description(markdown_file) == "Second summary."
    assert summarize.call_count == 2


@pytest.mark.parametrize(
    "cache_content",
    ["not json", json.dumps({"version": 999, "summaries": {}})],
)
def test_corrupt_or_incompatible_cache_regenerates(
    summary_generator, monkeypatch, tmp_path, cache_content
):
    """Bad cache files recover without suppressing generation."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    generator._summary_cache_path.parent.mkdir(parents=True)
    generator._summary_cache_path.write_text(cache_content, encoding="utf-8")
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert generator.get_page_description(markdown_file) == "Summary."
    call.assert_called_once()


def test_failed_cache_write_removes_temporary_file(
    summary_generator, monkeypatch, tmp_path
):
    """An interrupted atomic write does not leave its temporary file behind."""
    generator, _ = summary_generator(tmp_path)
    generator._summary_cache_path.parent.mkdir(parents=True)
    with patch("sphinx_llm.txt.json.dump", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            generator._save_summary_cache()
    temporary_files = generator._summary_cache_path.parent.glob(
        f".{generator._summary_cache_path.name}.*"
    )
    assert list(temporary_files) == []


def test_failed_cache_persistence_does_not_discard_summary(
    summary_generator, monkeypatch, tmp_path
):
    """A valid provider response remains usable when its cache cannot be saved."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with (
        patch("sphinx_llm.summary.summarize_text", return_value="Summary."),
        patch("sphinx_llm.txt.logger.warning") as warning,
        patch.object(
            generator,
            "_save_summary_cache",
            side_effect=OSError("read-only filesystem"),
        ),
    ):
        assert generator.get_page_description(markdown_file) == "Summary."
    warning.assert_called_once()
    assert "summaries will be regenerated" in warning.call_args.args[0]


def test_provider_failure_is_redacted(summary_generator, monkeypatch, tmp_path):
    """Provider failures become clear ExtensionErrors without credential leakage."""
    monkeypatch.setenv("TEST_API_KEY", "top-secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=APIConnectionError(
            message="request failed with top-secret",
            request=Request("POST", "https://example.com/v1/chat/completions"),
        ),
    ):
        with pytest.raises(ExtensionError, match="page") as error:
            generator.get_page_description(markdown_file)
    assert "top-secret" not in str(error.value)
    formatted = "".join(
        traceback.format_exception(
            type(error.value), error.value, error.value.__traceback__
        )
    )
    assert "top-secret" not in formatted


def test_unexpected_provider_error_propagates(summary_generator, monkeypatch, tmp_path):
    """Unexpected programming errors are not misreported as provider failures."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=RuntimeError("unexpected failure"),
    ):
        with pytest.raises(RuntimeError, match="unexpected failure"):
            generator.get_page_description(markdown_file)


def test_unchanged_second_build_uses_cache_without_credentials(
    summary_generator, monkeypatch, tmp_path
):
    """A cache hit does not import or contact the provider and needs no credential."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert generator.get_page_description(markdown_file) == "Summary."
    call.assert_called_once()

    monkeypatch.delenv("TEST_API_KEY")
    second, second_markdown_file = summary_generator(tmp_path)
    with patch("sphinx_llm.summary.summarize_text") as call:
        assert second.get_page_description(second_markdown_file) == "Summary."
    call.assert_not_called()


def test_api_key_rotation_does_not_invalidate_cache(
    summary_generator, monkeypatch, tmp_path
):
    """The credential value is excluded from the cache fingerprint."""
    monkeypatch.setenv("TEST_API_KEY", "secret-one")
    generator, markdown_file = summary_generator(tmp_path)
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary."):
        assert generator.get_page_description(markdown_file) == "Summary."

    monkeypatch.setenv("TEST_API_KEY", "secret-two")
    second, second_markdown_file = summary_generator(tmp_path)
    with patch("sphinx_llm.summary.summarize_text") as call:
        assert second.get_page_description(second_markdown_file) == "Summary."
    call.assert_not_called()


def test_api_key_environment_name_does_not_invalidate_cache(
    summary_generator, monkeypatch, tmp_path
):
    """Credential variable names are excluded from the cache fingerprint."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary."):
        assert generator.get_page_description(markdown_file) == "Summary."

    monkeypatch.setenv("CI_API_KEY", "secret")
    second, second_markdown_file = summary_generator(
        tmp_path, llms_txt_summary_api_key_env="CI_API_KEY"
    )
    with patch("sphinx_llm.summary.summarize_text") as call:
        assert second.get_page_description(second_markdown_file) == "Summary."
    call.assert_not_called()


def test_missing_credential_errors_but_empty_name_opts_out(
    summary_generator, monkeypatch, tmp_path
):
    """Named credentials are required; an empty name explicitly opts out."""
    monkeypatch.delenv("TEST_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-secret")
    generator, markdown_file = summary_generator(tmp_path)
    with pytest.raises(ExtensionError, match="API key"):
        generator.get_page_description(markdown_file)

    unauthenticated, unauthenticated_file = summary_generator(
        tmp_path / "local", llms_txt_summary_api_key_env=""
    )
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert unauthenticated.get_page_description(unauthenticated_file) == "Summary."
    assert call.call_args.kwargs["api_key_env"] == ""


def test_prompt_version_change_invalidates_cache(
    summary_generator, monkeypatch, tmp_path
):
    """Prompt revisions regenerate cached summaries."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=["First summary.", "Second summary."],
    ) as summarize:
        assert generator.get_page_description(markdown_file) == "First summary."
        monkeypatch.setattr("sphinx_llm.summary.SUMMARY_PROMPT_VERSION", 999)
        assert generator.get_page_description(markdown_file) == "Second summary."
    assert summarize.call_count == 2


def test_changing_one_page_only_regenerates_that_page(
    summary_generator, monkeypatch, tmp_path
):
    """Cache invalidation is page-granular."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, first_file = summary_generator(tmp_path)
    second_file = tmp_path / "second.html.md"
    second_file.write_text("# Second\n\nSecond page contents.", encoding="utf-8")
    generator._docname_by_output_file[second_file] = "second"
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=["First page.", "Second page.", "Updated first page."],
    ) as summarize:
        assert generator.get_page_description(first_file) == "First page."
        assert generator.get_page_description(second_file) == "Second page."
        first_file.write_text("# Page\n\nChanged page contents.", encoding="utf-8")
        assert generator.get_page_description(first_file) == "Updated first page."
        assert generator.get_page_description(second_file) == "Second page."
    assert summarize.call_count == 3


def test_custom_cache_path_from_environment(summary_generator, monkeypatch, tmp_path):
    """A relative configured cache path is resolved from the config directory."""
    generator, _ = summary_generator(tmp_path)
    monkeypatch.setenv("SPHINX_LLM_SUMMARY_CACHE_PATH", "cache/summaries.json")
    assert generator._summary_cache_path == tmp_path / "cache" / "summaries.json"


def test_all_environment_options(summary_generator, monkeypatch, tmp_path):
    """Every public environment variable maps to its documented option."""
    values = {
        "SPHINX_LLM_SUMMARY_ENABLED": "yes",
        "SPHINX_LLM_SUMMARY_PROVIDER": "openai-compatible",
        "SPHINX_LLM_SUMMARY_MODEL": "env-model",
        "SPHINX_LLM_SUMMARY_BASE_URL": "https://env.example/v1",
        "SPHINX_LLM_SUMMARY_API_KEY_ENV": "ENV_KEY",
        "SPHINX_LLM_SUMMARY_ALLOW_INSECURE_AUTH": "yes",
        "SPHINX_LLM_SUMMARY_MAX_INPUT_CHARS": "345",
        "SPHINX_LLM_SUMMARY_TIMEOUT": "12",
        "SPHINX_LLM_SUMMARY_CACHE_PATH": "env-cache.json",
        "SPHINX_LLM_SUMMARY_EXTRA_BODY": '{"reasoning_effort": "high"}',
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    generator, _ = summary_generator(tmp_path)
    options = generator._get_summary_options()
    assert options.enabled is True
    assert options.provider == "openai-compatible"
    assert options.model == "env-model"
    assert options.base_url == "https://env.example/v1"
    assert options.api_key_env == "ENV_KEY"
    assert options.allow_insecure_auth is True
    assert options.max_input_chars == 345
    assert options.timeout == 12
    assert options.cache_path == "env-cache.json"
    assert options.extra_body == {"reasoning_effort": "high"}


def test_default_disabled_path_does_not_import_provider_dependency(
    summary_generator, monkeypatch, tmp_path
):
    """Normal builds do not import provider code."""
    monkeypatch.delitem(sys.modules, "openai", raising=False)
    generator, markdown_file = summary_generator(
        tmp_path, llms_txt_summary_enabled=False
    )
    assert generator.get_page_description(markdown_file)
    assert "openai" not in sys.modules


def test_page_summary_disables_ambient_openai_defaults(
    summary_generator, monkeypatch, tmp_path
):
    """Dedicated options never inherit shared OPENAI_* environment settings."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ambient.example/v1")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "high")
    generator, markdown_file = summary_generator(tmp_path, llms_txt_summary_base_url="")
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert generator.get_page_description(markdown_file) == "Summary."
    assert call.call_args.kwargs["base_url"] == ""
    assert call.call_args.kwargs["reasoning_effort"] == ""
    assert call.call_args.kwargs["extra_body"] == {"reasoning_effort": "none"}
    assert call.call_args.kwargs["use_environment_defaults"] is False


def test_page_summary_forwards_extra_body(summary_generator, monkeypatch, tmp_path):
    """The configured request-body fields reach the provider unchanged."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    extra_body = {
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    generator, markdown_file = summary_generator(
        tmp_path, llms_txt_summary_extra_body=extra_body
    )
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert generator.get_page_description(markdown_file) == "Summary."
    assert call.call_args.kwargs["reasoning_effort"] == ""
    assert call.call_args.kwargs["extra_body"] == extra_body


def test_default_extra_body_keeps_existing_fingerprints(summary_generator, tmp_path):
    """Caches written before extra_body was configurable remain valid."""
    generator, _ = summary_generator(tmp_path)
    options = generator._get_summary_options()
    settings = {
        "allow_insecure_auth": options.allow_insecure_auth,
        "base_url": options.base_url,
        "max_input_chars": options.max_input_chars,
        "model": options.model,
        "prompt_version": 2,
        "provider": options.provider,
        "reasoning_effort": "none",
        "timeout": options.timeout,
    }
    previous = hashlib.sha256(
        (json.dumps(settings, sort_keys=True) + "\0" + "Markdown").encode()
    ).hexdigest()
    assert MarkdownGenerator._summary_fingerprint("Markdown", options, 2) == previous


@pytest.mark.parametrize(
    ("error_type", "provider_message", "expected"),
    [
        (
            "MissingGenerationDependenciesError",
            "missing provider dependency",
            r"pip install sphinx-llm\[gen\]",
        ),
        (
            "MalformedSummaryResponseError",
            "bad provider response",
            "malformed or empty summary",
        ),
    ],
)
def test_known_safe_provider_errors_remain_actionable(
    summary_generator, monkeypatch, tmp_path, error_type, provider_message, expected
):
    """Safe setup/response errors survive redaction with useful guidance."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    generator, markdown_file = summary_generator(tmp_path)
    error_class = getattr(import_module("sphinx_llm.summary"), error_type)
    with patch(
        "sphinx_llm.summary.summarize_text",
        side_effect=error_class(provider_message),
    ):
        with pytest.raises(ExtensionError, match=expected):
            generator.get_page_description(markdown_file)


def test_page_summary_rejects_key_over_remote_plain_http(
    summary_generator, monkeypatch, tmp_path
):
    """The page adapter preserves safe HTTPS guidance without leaking the key."""
    monkeypatch.setenv("TEST_API_KEY", "top-secret")
    generator, markdown_file = summary_generator(
        tmp_path, llms_txt_summary_base_url="http://models.example.com/v1"
    )
    with patch("openai.OpenAI") as mock_openai:
        with pytest.raises(ExtensionError, match="use HTTPS") as error:
            generator.get_page_description(markdown_file)
    mock_openai.assert_not_called()
    assert "top-secret" not in str(error.value)


def test_page_summary_can_allow_key_over_remote_plain_http(
    summary_generator, monkeypatch, tmp_path
):
    """An explicit opt-in forwards credentials to a trusted plain-HTTP endpoint."""
    monkeypatch.setenv("TEST_API_KEY", "top-secret")
    generator, markdown_file = summary_generator(
        tmp_path,
        llms_txt_summary_base_url="http://models.internal/v1",
        llms_txt_summary_allow_insecure_auth=True,
    )
    with patch("sphinx_llm.summary.summarize_text", return_value="Summary.") as call:
        assert generator.get_page_description(markdown_file) == "Summary."
    assert call.call_args.kwargs["allow_insecure_auth"] is True


@pytest.mark.parametrize(
    ("builder", "parallel"),
    [
        ("html", True),
        ("html", False),
        ("dirhtml", True),
        ("dirhtml", False),
    ],
)
def test_page_summaries_in_full_build_matrix(
    build_example_docs, monkeypatch, summary_server, builder, parallel
):
    """Generated summaries work across supported builders and build modes."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    base_url, requests = summary_server
    build = build_example_docs(
        builder,
        {
            "llms_txt_build_parallel": parallel,
            "llms_txt_summary_enabled": True,
            "llms_txt_summary_model": "test-model",
            "llms_txt_summary_base_url": base_url,
            "llms_txt_summary_api_key_env": "TEST_API_KEY",
        },
    )
    app, build_dir, _ = build

    content = (build_dir / "llms.txt").read_text(encoding="utf-8")
    apples_line = next(
        line for line in content.splitlines() if "apples" in line.lower()
    )
    assert apples_line.endswith(": Generated summary with Callback API.")
    assert "python_api.html.md#callback-api" not in apples_line

    authored = _get_html_meta_description(app, _HTML_META_PAGE)
    meta_line = next(line for line in content.splitlines() if _HTML_META_PAGE in line)
    assert meta_line.endswith(f": {authored}")
    assert requests
    assert all(authored not in str(request) for request in requests)


@pytest.mark.parametrize("parallel", [True, False])
def test_command_line_extra_body_reaches_markdown_build(
    build_example_docs, monkeypatch, summary_server, parallel
):
    """A ``-D`` dictionary override applies to every provider request.

    Sphinx folds ``-D name.key=value`` into the configuration and drops it from
    the overrides forwarded to the Markdown subprocess, which also generates
    docref summaries.
    """
    monkeypatch.setenv("TEST_API_KEY", "secret")
    base_url, requests = summary_server
    build_example_docs(
        "html",
        {
            "llms_txt_build_parallel": parallel,
            "llms_txt_summary_enabled": True,
            "llms_txt_summary_model": "test-model",
            "llms_txt_summary_base_url": base_url,
            "llms_txt_summary_api_key_env": "TEST_API_KEY",
            "llms_txt_summary_extra_body.reasoning_effort": "high",
        },
    )

    assert requests
    assert {request.get("reasoning_effort") for request in requests} == {"high"}


def test_disabled_generation_reuses_command_line_extra_body_cache(
    build_example_docs, monkeypatch, summary_server, tmp_path
):
    """Cached docref summaries keyed on a ``-D`` body survive disabled builds.

    Generation can be off while the cache is still read, so the Markdown
    subprocess must resolve the same request body as the primary build.
    """
    monkeypatch.setenv("TEST_API_KEY", "secret")
    base_url, requests = summary_server
    cache_path = tmp_path / "summaries.json"
    overrides = {
        "llms_txt_summary_model": "test-model",
        "llms_txt_summary_base_url": base_url,
        "llms_txt_summary_api_key_env": "TEST_API_KEY",
        "llms_txt_summary_cache_path": str(cache_path),
        "llms_txt_summary_extra_body.reasoning_effort": "high",
    }
    build_example_docs("html", {**overrides, "llms_txt_summary_enabled": True})
    assert requests
    cached = json.loads(cache_path.read_text(encoding="utf-8"))["summaries"]
    docref_keys = {key for key in cached if key.startswith("docref:")}
    assert docref_keys

    _, build_dir, _ = build_example_docs(
        "html", {**overrides, "llms_txt_summary_enabled": False}
    )

    cached = json.loads(cache_path.read_text(encoding="utf-8"))["summaries"]
    assert docref_keys <= set(cached)
    markdown = (build_dir / "test.html.md").read_text(encoding="utf-8")
    assert "Generated summary with" in markdown


def test_page_summary_reports_missing_generation_dependencies(
    clear_summary_environment, summary_generator, monkeypatch, tmp_path
):
    """A missing openai package on a cache miss points users at the gen extra."""
    monkeypatch.setenv("TEST_API_KEY", "secret")
    monkeypatch.setitem(sys.modules, "openai", None)
    generator, markdown_file = summary_generator(tmp_path)
    with pytest.raises(ExtensionError, match=r"pip install sphinx-llm\[gen\]"):
        generator.get_page_description(markdown_file)
