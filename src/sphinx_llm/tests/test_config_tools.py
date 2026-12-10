# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for sphinx_llm.config_tools."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from sphinx_llm import config_tools
from sphinx_llm.config_tools import PrimaryConfigChange


class _FakeConfig:
    """Minimal Sphinx Config stand-in supporting filter() and membership."""

    def __init__(self, values: dict[str, object], registered: set[str] | None = None):
        self._values = values
        self._registered = set(values) if registered is None else set(registered)
        for name, value in values.items():
            setattr(self, name, value)

    def filter(self, rebuild: str):
        assert rebuild == "env"
        return [SimpleNamespace(name=k, value=v) for k, v in self._values.items()]

    def __contains__(self, name: str) -> bool:
        return name in self._registered


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        0,
        70,
        -12,
        0.0,
        3.14,
        "",
        "hide",
        [],
        [1, "two", None, True, 2.5],
        (),
        ("a", 2, (True, None)),
        set(),
        {"a", "b", 3},
        frozenset(),
        frozenset({"x", ("y", 1)}),
        Path("docs/source"),
        Path("/abs/path"),
        {},
        {"plain": "dict", "nested": [1, {"k": (2, 3)}]},
        {1: "int-key", ("a", 2): Path("sub"), None: frozenset({"z"})},
        {config_tools.PRIMARY_CONFIG_TYPE_KEY: "literal-user-key", "other": 42},
        {
            "nested_collision": {
                config_tools.PRIMARY_CONFIG_TYPE_KEY: "path",
                "value": 1,
            }
        },
    ],
)
def test_encode_decode_round_trip(value):
    """Supported Python/Sphinx config values round-trip with exact types preserved."""
    change = PrimaryConfigChange(value=value, has_baseline=True, baseline=value)
    raw = config_tools.dump_primary_config({"opt": change})
    loaded = config_tools.load_primary_config(raw)
    assert loaded == {"opt": change}
    assert type(loaded["opt"].value) is type(value)
    assert type(loaded["opt"].baseline) is type(value)


def test_path_subclass_round_trips_as_path():
    """Path subclasses (such as Sphinx's _StrPath) serialize as Path."""

    class _SubPath(type(Path())):
        pass

    raw = config_tools.dump_primary_config(
        {"dir": PrimaryConfigChange(value=_SubPath("docs/api"))}
    )
    loaded = config_tools.load_primary_config(raw)
    assert loaded == {"dir": PrimaryConfigChange(value=Path("docs/api"))}
    assert isinstance(loaded["dir"].value, Path)


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        object(),
        lambda x: x,
        b"bytes",
        [1, object()],
        ("ok", float("inf")),
        {"nested": object()},
        {object(): "bad-key"},
    ],
)
def test_encode_rejects_unsupported_and_non_finite_values(value):
    """Unsupported types and non-finite floats raise TypeError."""
    with pytest.raises(TypeError):
        config_tools.encode_config_value(value)


@pytest.mark.parametrize(
    "raw",
    [
        "{not valid json",
        "[]",
        '"a string"',
        "123",
        json.dumps({"opt": "not-an-entry-dict"}),
        json.dumps({"opt": {"baseline": 1}}),
        json.dumps(
            {"opt": {"value": {config_tools.PRIMARY_CONFIG_TYPE_KEY: "unknown"}}}
        ),
        json.dumps(
            {
                "opt": {
                    "value": {config_tools.PRIMARY_CONFIG_TYPE_KEY: "path", "value": 1}
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {
                        config_tools.PRIMARY_CONFIG_TYPE_KEY: "tuple",
                        "value": "no",
                    }
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {config_tools.PRIMARY_CONFIG_TYPE_KEY: "set", "value": {}}
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {
                        config_tools.PRIMARY_CONFIG_TYPE_KEY: "frozenset",
                        "value": 1,
                    }
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {config_tools.PRIMARY_CONFIG_TYPE_KEY: "dict", "items": {}}
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {
                        config_tools.PRIMARY_CONFIG_TYPE_KEY: "dict",
                        "items": ["bad"],
                    }
                }
            }
        ),
        json.dumps(
            {
                "opt": {
                    "value": {
                        config_tools.PRIMARY_CONFIG_TYPE_KEY: "dict",
                        "items": [[1, 2, 3]],
                    }
                }
            }
        ),
    ],
)
def test_load_primary_config_rejects_malformed_payloads(raw):
    """Malformed JSON or invalid tagged entries raise ValueError."""
    with pytest.raises(ValueError):
        config_tools.load_primary_config(raw)


def test_snapshot_env_config_deep_copies_and_skips_uncopyable():
    """snapshot_env_config isolates mutable values and skips uncopyable ones."""

    class _Uncopyable:
        def __deepcopy__(self, memo):
            raise TypeError("cannot deepcopy")

    items = ["initial"]
    config = _FakeConfig({"mutable": items, "uncopyable": _Uncopyable(), "num": 5})

    snapshot = config_tools.snapshot_env_config(config)
    items.append("mutated")

    assert snapshot == {"mutable": ["initial"], "num": 5}


def test_changed_env_config_filters_unchanged_extensions_and_unserializable():
    """Only changed, serializable, non-extensions env options are returned with baselines."""

    class _BrokenEq:
        def __eq__(self, other):
            raise RuntimeError("comparison failed")

    values: dict[str, object] = {
        "extensions": ["sphinx_llm.txt"],
        "unchanged_list": ["a"],
        "changed_int": 1,
        "changed_list": ["a"],
        "changed_unserializable": "before",
        "broken_eq": _BrokenEq(),
    }
    config = _FakeConfig(values)
    snapshot = config_tools.snapshot_env_config(config)

    values["extensions"] = ["sphinx_llm.txt", "extra"]
    values["changed_int"] = 70
    values["changed_list"].append("b")
    values["changed_unserializable"] = object()
    # Replace broken_eq (unserializable baseline) with a serializable value.
    values["broken_eq"] = "after"
    # Simulate an option not present in the original snapshot (e.g. uncopyable before).
    values["added_later"] = ("x", 1)

    changed = config_tools.changed_env_config(config, snapshot)
    assert changed == {
        "changed_int": PrimaryConfigChange(value=70, has_baseline=True, baseline=1),
        "changed_list": PrimaryConfigChange(
            value=["a", "b"], has_baseline=True, baseline=["a"]
        ),
        "broken_eq": PrimaryConfigChange(value="after", has_baseline=False),
        "added_later": PrimaryConfigChange(value=("x", 1), has_baseline=False),
    }


def test_write_primary_config_returns_none_when_nothing_changed(tmp_path):
    """No file is written and no info message is logged when nothing changed."""
    config = _FakeConfig({"opt": "same"})
    snapshot = config_tools.snapshot_env_config(config)

    with patch("sphinx_llm.config_tools.logger.info") as info:
        result = config_tools.write_primary_config(config, snapshot, tmp_path)

    assert result is None
    info.assert_not_called()
    assert not (tmp_path / config_tools.PRIMARY_CONFIG_FILENAME).exists()


def test_write_primary_config_writes_json_and_logs(tmp_path):
    """Changed values and baselines are written to _primary_config.json and logged sorted."""
    values = {"z_opt": 1, "a_opt": "before", "same": True}
    config = _FakeConfig(values)
    snapshot = config_tools.snapshot_env_config(config)
    values["z_opt"] = 70
    values["a_opt"] = "hide"

    with patch("sphinx_llm.config_tools.logger.info") as info:
        path = config_tools.write_primary_config(config, snapshot, tmp_path)

    assert path == tmp_path / config_tools.PRIMARY_CONFIG_FILENAME
    assert config_tools.load_primary_config(path.read_text(encoding="utf-8")) == {
        "z_opt": PrimaryConfigChange(value=70, has_baseline=True, baseline=1),
        "a_opt": PrimaryConfigChange(
            value="hide", has_baseline=True, baseline="before"
        ),
    }
    info.assert_called_once()
    assert info.call_args.args[1] == "a_opt, z_opt"


def test_apply_primary_config_noop_when_env_unset(monkeypatch):
    """No warning and no mutation occur when SPHINX_LLM_PRIMARY_CONFIG is unset."""
    monkeypatch.delenv(config_tools.PRIMARY_CONFIG_ENV, raising=False)
    config = _FakeConfig({"opt": "original"})

    with patch("sphinx_llm.config_tools.logger.warning") as warning:
        config_tools.apply_primary_config(SimpleNamespace(), config)

    warning.assert_not_called()
    assert config.opt == "original"


def test_apply_primary_config_applies_known_keys_only(tmp_path, monkeypatch):
    """Only keys registered on the target config are restored."""
    config_file = tmp_path / config_tools.PRIMARY_CONFIG_FILENAME
    config_file.write_text(
        config_tools.dump_primary_config(
            {
                "known": PrimaryConfigChange(
                    value=("a", 70), has_baseline=True, baseline=None
                ),
                "no_baseline": PrimaryConfigChange(value="applied"),
                "unknown_html_only": PrimaryConfigChange(value="ignored"),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(config_tools.PRIMARY_CONFIG_ENV, str(config_file))
    config = _FakeConfig(
        {"known": None, "no_baseline": "before"}, registered={"known", "no_baseline"}
    )

    config_tools.apply_primary_config(SimpleNamespace(), config)

    assert config.known == ("a", 70)
    assert config.no_baseline == "applied"
    assert not hasattr(config, "unknown_html_only")


def test_apply_primary_config_preserves_markdown_specific_values(tmp_path, monkeypatch):
    """Options customized for the Markdown sub-build are not overwritten."""

    class _BrokenEq:
        def __eq__(self, other):
            raise RuntimeError("boom")

    config_file = tmp_path / config_tools.PRIMARY_CONFIG_FILENAME
    config_file.write_text(
        config_tools.dump_primary_config(
            {
                "rst_prolog": PrimaryConfigChange(
                    value="HTML prefix\nHTML extra",
                    has_baseline=True,
                    baseline="HTML prefix",
                ),
                "toc_object_entries_show_parents": PrimaryConfigChange(
                    value="hide",
                    has_baseline=True,
                    baseline="domain",
                ),
                "broken_eq": PrimaryConfigChange(
                    value="primary",
                    has_baseline=True,
                    baseline="baseline",
                ),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(config_tools.PRIMARY_CONFIG_ENV, str(config_file))
    broken = _BrokenEq()
    config = _FakeConfig(
        {
            "rst_prolog": "Markdown prefix",
            "toc_object_entries_show_parents": "domain",
            "broken_eq": broken,
        }
    )

    config_tools.apply_primary_config(SimpleNamespace(), config)

    assert config.rst_prolog == "Markdown prefix"
    assert config.toc_object_entries_show_parents == "hide"
    assert config.broken_eq is broken


@pytest.mark.parametrize(
    "payload",
    [
        None,  # missing file
        "{not valid json",
        "[]",
        json.dumps(
            {"opt": {"value": {config_tools.PRIMARY_CONFIG_TYPE_KEY: "unknown"}}}
        ),
    ],
)
def test_apply_primary_config_warns_on_missing_or_corrupt_file(
    tmp_path, monkeypatch, payload
):
    """Missing or corrupt primary config files log a warning and leave config intact."""
    config_file = tmp_path / config_tools.PRIMARY_CONFIG_FILENAME
    if payload is not None:
        config_file.write_text(payload, encoding="utf-8")
    monkeypatch.setenv(config_tools.PRIMARY_CONFIG_ENV, str(config_file))
    config = _FakeConfig({"opt": "original"})

    with patch("sphinx_llm.config_tools.logger.warning") as warning:
        config_tools.apply_primary_config(SimpleNamespace(), config)

    warning.assert_called_once()
    assert config.opt == "original"
