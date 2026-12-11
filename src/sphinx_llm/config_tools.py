# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Utilities for passing primary-build env configuration to a Markdown sub-build.

Sphinx evaluates ``BuildEnvironment._config_status()`` immediately after
``config-inited`` (before ``builder-inited``) using ``Config.filter("env")``.
When an HTML theme or HTML-only extension mutates ``env``-rebuild options after
``conf.py`` loads, a sequential **Markdown sub-build** that reuses the
**Primary build**'s doctrees would otherwise see different configuration and
invalidate the cache.

Sphinx does not provide a safe, typed serializer for passing arbitrary config
values across processes: ``-D`` overrides only coerce a small subset of types
(and leave options with ``default=None`` as strings), ``Config.__getstate__``
relies on ``pickle``, and ``sphinx.util._serialise`` is one-way (hashing and
stringification only). This module provides JSON serialization with tagged
type markers for common Python/Sphinx config value types.
"""

from __future__ import annotations

import copy
import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sphinx.application import Sphinx
from sphinx.util import logging

logger = logging.getLogger(__name__)

# Path to the env-rebuild config values the primary build changed after
# conf.py was loaded, for a Markdown sub-build that reuses its doctrees.
PRIMARY_CONFIG_ENV = "SPHINX_LLM_PRIMARY_CONFIG"
PRIMARY_CONFIG_FILENAME = "_primary_config.json"
PRIMARY_CONFIG_TYPE_KEY = "__sphinx_llm_type__"
# Run after conf.py and other extensions' config-inited handlers.
CONFIG_SNAPSHOT_PRIORITY = 900
# Options that must never be transferred from the Primary build's post-conf.py
# mutations into the Markdown sub-build:
# - ``extensions`` is forwarded explicitly via ``-D``.
# - ``llms_txt_summary_*`` controls LLM generation, endpoints, and auth policy
#   and has its own precedence rules (see ADR 0013 and ADR 0015).
EXCLUDED_CONFIG_NAMES = frozenset({"extensions"})
EXCLUDED_CONFIG_PREFIXES = ("llms_txt_summary_",)


def _is_excluded_config_name(name: str) -> bool:
    """Return whether ``name`` must not be transferred via primary-config handoff."""
    return name in EXCLUDED_CONFIG_NAMES or name.startswith(EXCLUDED_CONFIG_PREFIXES)


@dataclass(frozen=True)
class PrimaryConfigChange:
    """A changed primary-build config option and its ``config-inited`` baseline."""

    value: Any
    baseline: Any


def env_config_values(config: Any) -> dict[str, Any]:
    """Return the current values of config options that invalidate doctrees."""
    return {item.name: item.value for item in config.filter("env")}


def snapshot_env_config(config: Any) -> dict[str, Any]:
    """Deep-copy current ``env``-rebuild config values for later diffing.

    Values that cannot be deep-copied are omitted from the snapshot.
    """
    snapshot: dict[str, Any] = {}
    for name, value in env_config_values(config).items():
        try:
            snapshot[name] = copy.deepcopy(value)
        except Exception:
            continue
    return snapshot


def encode_config_value(value: Any) -> Any:
    """Encode a Sphinx config value into a JSON-serializable structure.

    Supports JSON primitives (excluding non-finite floats), ``list``, ``tuple``,
    ``set``, ``frozenset``, ``Path`` (including subclasses such as
    ``PosixPath``/``WindowsPath``/Sphinx ``_StrPath``), and ``dict`` (including
    dicts with non-string keys or keys colliding with ``PRIMARY_CONFIG_TYPE_KEY``).
    Raises ``TypeError`` for unsupported types.
    """
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise TypeError(f"Non-finite float is not JSON-serializable: {value!r}")
        return value
    if isinstance(value, Path):
        return {PRIMARY_CONFIG_TYPE_KEY: "path", "value": str(value)}
    if type(value) is list:
        return [encode_config_value(item) for item in value]
    if type(value) is tuple:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "tuple",
            "value": [encode_config_value(item) for item in value],
        }
    if type(value) is set:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "set",
            "value": [encode_config_value(item) for item in value],
        }
    if type(value) is frozenset:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "frozenset",
            "value": [encode_config_value(item) for item in value],
        }
    if type(value) is dict:
        if all(type(k) is str for k in value) and PRIMARY_CONFIG_TYPE_KEY not in value:
            return {k: encode_config_value(v) for k, v in value.items()}
        return {
            PRIMARY_CONFIG_TYPE_KEY: "dict",
            "items": [
                [encode_config_value(k), encode_config_value(v)]
                for k, v in value.items()
            ],
        }
    raise TypeError(f"Unsupported primary config value type: {type(value).__name__}")


def decode_config_value(value: Any) -> Any:
    """Decode a JSON structure produced by :func:`encode_config_value`."""
    if isinstance(value, list):
        return [decode_config_value(item) for item in value]
    if isinstance(value, dict):
        if PRIMARY_CONFIG_TYPE_KEY in value:
            kind = value[PRIMARY_CONFIG_TYPE_KEY]
            if kind == "path":
                if not isinstance(value.get("value"), str):
                    raise ValueError("Invalid encoded path value")
                return Path(value["value"])
            if kind == "tuple":
                if not isinstance(value.get("value"), list):
                    raise ValueError("Invalid encoded tuple value")
                return tuple(decode_config_value(v) for v in value["value"])
            if kind == "set":
                if not isinstance(value.get("value"), list):
                    raise ValueError("Invalid encoded set value")
                return {decode_config_value(v) for v in value["value"]}
            if kind == "frozenset":
                if not isinstance(value.get("value"), list):
                    raise ValueError("Invalid encoded frozenset value")
                return frozenset(decode_config_value(v) for v in value["value"])
            if kind == "dict":
                items = value.get("items")
                if not isinstance(items, list):
                    raise ValueError("Invalid encoded dict value")
                decoded = {}
                for entry in items:
                    if not isinstance(entry, list) or len(entry) != 2:
                        raise ValueError("Invalid encoded dict item")
                    k, v = entry
                    decoded[decode_config_value(k)] = decode_config_value(v)
                return decoded
            raise ValueError(f"Unknown encoded primary config type: {kind!r}")
        return {k: decode_config_value(v) for k, v in value.items()}
    return value


def dump_primary_config(changes: Mapping[str, PrimaryConfigChange]) -> str:
    """Serialize changed primary config entries as JSON."""
    encoded: dict[str, dict[str, Any]] = {}
    for name, change in changes.items():
        encoded[name] = {
            "value": encode_config_value(change.value),
            "baseline": encode_config_value(change.baseline),
        }
    return json.dumps(encoded, allow_nan=False)


def load_primary_config(raw: str) -> dict[str, PrimaryConfigChange]:
    """Deserialize changed primary config entries from JSON."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Primary config payload must be a JSON object")
    changes: dict[str, PrimaryConfigChange] = {}
    for name, entry in payload.items():
        if (
            not isinstance(entry, dict)
            or "value" not in entry
            or "baseline" not in entry
        ):
            raise ValueError(f"Invalid primary config entry for {name!r}")
        changes[name] = PrimaryConfigChange(
            value=decode_config_value(entry["value"]),
            baseline=decode_config_value(entry["baseline"]),
        )
    return changes


def changed_env_config(
    config: Any, snapshot: Mapping[str, Any]
) -> dict[str, PrimaryConfigChange]:
    """Return serializable ``env``-rebuild values changed since ``snapshot``.

    HTML themes and other builder-specific extensions may set ``env``-rebuild
    options at ``builder-inited`` (for example ``nvidia-sphinx-theme`` sets
    ``toc_object_entries_show_parents``). Recording the ``config-inited``
    baseline alongside each changed value lets the sub-build preserve options
    that ``conf.py`` deliberately sets differently when the
    ``sphinx_llm_markdown`` tag is active. Options without a serializable
    baseline are skipped rather than applied unconditionally.
    """
    changed: dict[str, PrimaryConfigChange] = {}
    for name, value in env_config_values(config).items():
        if _is_excluded_config_name(name) or name not in snapshot:
            continue
        baseline = snapshot[name]
        try:
            if baseline == value:
                continue
        except Exception:
            pass
        try:
            encode_config_value(baseline)
            encode_config_value(value)
        except TypeError:
            continue
        changed[name] = PrimaryConfigChange(value=value, baseline=baseline)
    return changed


def write_primary_config(
    config: Any, snapshot: Mapping[str, Any], target_dir: Path
) -> Path | None:
    """Write changed ``env``-rebuild values to ``target_dir`` if any exist."""
    changed = changed_env_config(config, snapshot)
    if not changed:
        return None
    logger.info(
        "Passing config changed after conf.py to the markdown build so it "
        "can reuse doctrees: %s",
        ", ".join(sorted(changed)),
    )
    path = target_dir / PRIMARY_CONFIG_FILENAME
    path.write_text(dump_primary_config(changed), encoding="utf-8")
    return path


def apply_primary_config(app: Sphinx, config: Any) -> None:
    """Restore ``env``-rebuild values the primary build set after loading ``conf.py``.

    Sphinx compares these against the pickled environment before any
    ``builder-inited`` handler runs, so they must be applied at
    ``config-inited`` for the Markdown sub-build to reuse the primary doctrees.
    Each transferred value is only applied when the sub-build still has the
    same baseline as the primary build, preserving values that ``conf.py``
    intentionally customized for ``sphinx_llm_markdown``.
    """
    path = os.environ.get(PRIMARY_CONFIG_ENV)
    if not path:
        return
    try:
        changes = load_primary_config(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not load primary build config from %s: %s", path, exc)
        return
    for name, change in changes.items():
        if _is_excluded_config_name(name) or name not in config:
            continue
        try:
            if getattr(config, name) != change.baseline:
                continue
        except Exception:
            continue
        setattr(config, name, change.value)
