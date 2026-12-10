# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""
Sphinx extension to generate markdown files alongside HTML files.

This extension hooks into the Sphinx build process to create markdown versions
of all documents using the sphinx_markdown_builder.
"""

from __future__ import annotations

import copy
import hashlib
import html
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from enum import Enum
from importlib.metadata import PackageNotFoundError, metadata
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import docutils.nodes
from sphinx.application import Sphinx
from sphinx.environment import BuildEnvironment
from sphinx.errors import ExtensionError
from sphinx.util import logging
from sphinx.util.matching import patmatch
from sphinx.util.osutil import relative_uri

from .extract_prose import extract_prose, markdown_lines_to_plain_text
from .markdown_builder import (
    LINK_TARGETS_FILENAME,
    LINK_TOKEN_PREFIX,
    PRESERVE_UNKNOWN_NODES_CONFIG,
    SUPPRESS_UNKNOWN_NODE_WARNINGS_CONFIG,
    LinkTarget,
    SphinxLlmMarkdownBuilder,
    validate_suppress_unknown_node_warnings,
)
from .summary import (
    DEFAULT_API_KEY_ENV,
    DEFAULT_EXTRA_BODY,
    DEFAULT_REASONING_EFFORT,
)
from .version import __version__

logger = logging.getLogger(__name__)

EXTRA_BODY_CONFIG = "llms_txt_summary_extra_body"
EXTRA_BODY_ENV = "SPHINX_LLM_SUMMARY_EXTRA_BODY"
# Path to the env-rebuild config values the primary build changed after
# conf.py was loaded, for a Markdown sub-build that reuses its doctrees.
PRIMARY_CONFIG_ENV = "SPHINX_LLM_PRIMARY_CONFIG"
PRIMARY_CONFIG_FILENAME = "_primary_config.json"
PRIMARY_CONFIG_TYPE_KEY = "__sphinx_llm_type__"
# Run after conf.py and other extensions' config-inited handlers.
CONFIG_SNAPSHOT_PRIORITY = 900
LINK_TOKEN_PATTERN = re.compile(rf"{re.escape(LINK_TOKEN_PREFIX)}[0-9a-f]{{32}}")
UNKNOWN_NODE_WARNING_PATTERN = re.compile(
    r"^(?:(?P<source>.+?):(?:(?P<line>[0-9]+):|:)\s+)?WARNING:\s+"
    r"(?P<message>unknown node type: .+)$"
)
SUMMARY_CACHE_VERSION = 1
SITEMAP_TEXT_TRANSLATION = str.maketrans(
    {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        "\\": "&#92;",
        "[": "&#91;",
        "]": "&#93;",
        "`": "&#96;",
        "*": "&#42;",
        "_": "&#95;",
    }
)


def _findall(node: docutils.nodes.Node, condition):
    """Find matching nodes using the API available in this docutils version."""
    findall = getattr(node, "findall", None)
    if findall is not None:
        return findall(condition)
    return node.traverse(condition)


def _add_audience_tags(app: Sphinx) -> None:
    """Let Sphinx's native ``only`` directive select the build's audience."""
    is_agent = app.builder.name == SphinxLlmMarkdownBuilder.name
    # Audience tags describe the output, not author-supplied overrides. Normalize
    # CLI/conf.py tags so exactly one audience is selected for every builder.
    app.tags.remove("human" if is_agent else "agent")
    app.tags.add("agent" if is_agent else "human")
    # Sphinx 9.1 caches evaluated conditions without invalidating them on tag
    # changes. Discard results computed by conf.py before normalization. Older
    # Sphinx versions have no condition cache. Keep the Tags object itself so
    # builders and extensions holding references see the same normalized tags.
    getattr(app.tags, "_condition_cache", {}).clear()


def _serialize_sitemap_text(value: str) -> str:
    """Return one-line text that is safe inside a generated file-list entry."""
    value = re.sub(r"[^\S\r\n]*(?:\r\n?|\n)+[^\S\r\n]*", " ", value).strip()
    escaped = []
    for index, character in enumerate(value):
        if (
            character == "_"
            and index > 0
            and index + 1 < len(value)
            and value[index - 1].isalnum()
            and value[index + 1].isalnum()
        ):
            escaped.append(character)
        else:
            escaped.append(character.translate(SITEMAP_TEXT_TRANSLATION))
    return "".join(escaped)


def _serialize_sitemap_destination(value: str) -> str:
    """Quote a generated URI without changing its existing URI structure."""
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value) or value.startswith("//"):
        parsed = urlsplit(value)
        return urlunsplit(
            (
                parsed.scheme,
                quote(parsed.netloc, safe="!$&'*+,-.:;=@[]%"),
                quote(parsed.path, safe="/%"),
                quote(parsed.query, safe="!$&'*+,-./:;=?@_~%"),
                quote(parsed.fragment, safe="!$&'*+,-./:;=?@_~%"),
            )
        )

    path_and_query, fragment_separator, fragment = value.partition("#")
    path, query_separator, query = path_and_query.partition("?")
    destination = quote(path, safe="/%")
    if query_separator:
        destination += "?" + quote(query, safe="!$&'*+,-./:;=?@_~%")
    if fragment_separator:
        destination += "#" + quote(fragment, safe="!$&'*+,-./:;=?@_~%")
    return destination


def _serialize_sitemap_entry(
    label: str, destination: str, description: str | None = None
) -> str:
    """Serialize one generated llms.txt file-list entry."""
    entry = (
        f"- [{_serialize_sitemap_text(label)}]"
        f"({_serialize_sitemap_destination(destination)})"
    )
    if description is not None:
        entry += f": {_serialize_sitemap_text(extract_prose(description))}"
    return entry


def _published_html_path(app: Sphinx, docname: str) -> PurePosixPath:
    """Return a document's canonical HTML output path below the build root."""
    outdir = Path(app.builder.outdir).resolve()
    output_path = Path(app.builder.get_outfilename(docname)).resolve()
    try:
        relative_path = output_path.relative_to(outdir)
    except ValueError as exc:
        raise ExtensionError(
            f"HTML output path for document {docname!r} escapes the build directory"
        ) from exc
    return PurePosixPath(relative_path.as_posix())


def _nested_index_paths(app: Sphinx, docnames: Iterable[str]) -> set[PurePosixPath]:
    """Return all generated indexes implied by published document paths."""
    indexes = {PurePosixPath("llms.txt")}
    for docname in docnames:
        output_directory = _published_html_path(app, docname).parent
        for directory in (output_directory, *output_directory.parents):
            if directory == PurePosixPath("."):
                break
            indexes.add(directory / "llms.txt")
    return indexes


def _most_specific_index_path(
    page_output_path: PurePosixPath,
    index_paths: Iterable[PurePosixPath],
) -> PurePosixPath:
    """Select the deepest generated index whose directory contains a page."""
    if page_output_path.is_absolute() or ".." in page_output_path.parts:
        raise ExtensionError("HTML output path must be relative to the build directory")

    page_directory = page_output_path.parent
    candidates = []
    for index_path in index_paths:
        if (
            index_path.is_absolute()
            or ".." in index_path.parts
            or index_path.name != "llms.txt"
        ):
            raise ExtensionError(
                "Generated llms.txt index paths must stay within the build directory"
            )
        index_directory = index_path.parent
        if index_directory == PurePosixPath(".") or (
            index_directory == page_directory
            or index_directory in page_directory.parents
        ):
            candidates.append(index_path)

    return max(
        candidates, key=lambda path: len(path.parts), default=PurePosixPath("llms.txt")
    )


def _validated_exclude_patterns(app: Sphinx) -> list[str]:
    """Return validated document patterns excluded from generated indexes."""
    exclude_patterns = getattr(app.config, "llms_txt_exclude", [])
    if exclude_patterns is None or isinstance(exclude_patterns, str):
        raise ExtensionError(
            "llms_txt_exclude must be an iterable of strings, not None or a string"
        )
    if not isinstance(exclude_patterns, Iterable):
        raise ExtensionError("llms_txt_exclude must be an iterable of strings")
    patterns = list(exclude_patterns)
    if not all(isinstance(pattern, str) for pattern in patterns):
        raise ExtensionError("llms_txt_exclude must be an iterable of strings")
    return patterns


def _get_llms_txt_index_paths(app: Sphinx) -> set[PurePosixPath]:
    """Return all nested ``llms.txt`` indexes of the published documents.

    They depend on every published document, so callers that need them for
    many documents should compute them once. They are only generated if
    ``llms_txt_nested_enabled`` is set, which callers have to check.
    """
    exclude_patterns = _validated_exclude_patterns(app)
    included_docnames = (
        candidate
        for candidate in app.env.found_docs
        if not any(patmatch(candidate, pattern) for pattern in exclude_patterns)
    )
    return _nested_index_paths(app, included_docnames)


def get_llms_txt_index_path(
    app: Sphinx,
    docname: str,
    index_paths: Iterable[PurePosixPath] | None = None,
) -> PurePosixPath:
    """Return the most-specific generated ``llms.txt`` covering a document.

    The path is POSIX and relative to the HTML build root so discovery metadata
    can render it relative to the current page. The root index is the fallback.
    ``index_paths`` are the result of ``_get_llms_txt_index_paths``, which is
    called if they are not given.
    """
    if not getattr(app.config, "llms_txt_nested_enabled", True):
        return PurePosixPath("llms.txt")

    if index_paths is None:
        index_paths = _get_llms_txt_index_paths(app)
    return _most_specific_index_path(_published_html_path(app, docname), index_paths)


@dataclass(frozen=True)
class SummaryOptions:
    """Effective configuration for llms.txt page-summary generation."""

    enabled: bool
    provider: str
    model: str
    base_url: str
    api_key_env: str
    allow_insecure_auth: bool
    max_input_chars: int
    timeout: int
    cache_path: str
    extra_body: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_EXTRA_BODY))


class MarkdownLayout(str, Enum):
    """Published Markdown path layout."""

    APPEND = "append"
    APPEND_NO_SLASH = "append-no-slash"
    REPLACE = "replace"


SUFFIX_MODE_ALIASES = {"both": "auto"}
SUFFIX_MODES = ("auto", "append", "replace", "file-suffix", "url-suffix")
SUPPORTED_SUFFIX_MODES = (*SUFFIX_MODES, *SUFFIX_MODE_ALIASES)
DEPRECATED_SUFFIX_MODES = {
    "both": "auto",
    "file-suffix": "append",
    "url-suffix": "append",
}


def normalize_suffix_mode(suffix_mode: str) -> str:
    """Return the effective v2 suffix mode for a configured value."""
    effective_mode = SUFFIX_MODE_ALIASES.get(suffix_mode, suffix_mode)
    if effective_mode not in SUFFIX_MODES:
        valid_modes = ", ".join(repr(mode) for mode in SUPPORTED_SUFFIX_MODES)
        raise ExtensionError(
            f"Invalid llms_txt_suffix_mode: {suffix_mode!r}. "
            f"Must be one of: {valid_modes}"
        )
    return effective_mode


def resolve_markdown_targets(
    builder_name: str,
    docname: str,
    suffix_mode: str,
    outdir: Path,
) -> tuple[dict[MarkdownLayout, Path], MarkdownLayout]:
    """Resolve every published target and the canonical layout for a document."""
    effective_mode = normalize_suffix_mode(suffix_mode)
    doc_path = Path(docname)

    if builder_name == "dirhtml":
        if doc_path == Path("index"):
            html_target = outdir / "index.html"
            append_no_slash_target = outdir / "index.md"
            has_no_slash_url = False
        elif doc_path.name == "index":
            html_target = outdir / doc_path.parent / "index.html"
            append_no_slash_target = (
                outdir / doc_path.parent.parent / f"{doc_path.parent.name}.md"
            )
            has_no_slash_url = True
        else:
            html_target = outdir / doc_path / "index.html"
            append_no_slash_target = outdir / doc_path.parent / f"{doc_path.name}.md"
            has_no_slash_url = True
    else:
        html_target = outdir / doc_path.parent / f"{doc_path.name}.html"
        append_no_slash_target = Path(f"{html_target}.md")
        has_no_slash_url = False

    append_target = Path(f"{html_target}.md")
    replace_target = html_target.with_suffix(".md")

    if effective_mode == "replace":
        return {MarkdownLayout.REPLACE: replace_target}, MarkdownLayout.REPLACE
    if effective_mode == "file-suffix":
        return {MarkdownLayout.APPEND: append_target}, MarkdownLayout.APPEND
    if effective_mode == "url-suffix":
        if builder_name != "dirhtml":
            return {MarkdownLayout.APPEND: append_target}, MarkdownLayout.APPEND
        return (
            {MarkdownLayout.APPEND_NO_SLASH: append_no_slash_target},
            MarkdownLayout.APPEND_NO_SLASH,
        )
    targets = {MarkdownLayout.APPEND: append_target}
    if effective_mode == "append":
        if has_no_slash_url:
            targets[MarkdownLayout.APPEND_NO_SLASH] = append_no_slash_target
        return targets, MarkdownLayout.APPEND
    if effective_mode == "auto":
        if has_no_slash_url:
            targets[MarkdownLayout.APPEND_NO_SLASH] = append_no_slash_target
        targets[MarkdownLayout.REPLACE] = replace_target
        return targets, MarkdownLayout.APPEND
    raise AssertionError(f"Unhandled normalized suffix mode: {effective_mode!r}")


class MarkdownGenerator:
    """Generates markdown files using sphinx_markdown_builder."""

    def __init__(self, app: Sphinx):
        self.app = app
        self.generated_markdown_files = []  # Track generated markdown files
        self._docname_by_output_file: dict[Path, str] = {}  # output file → docname
        self._markdown_file_by_docname: dict[str, Path] = {}
        self._link_target_by_token: dict[str, LinkTarget] = {}
        self.outdir = None
        self.md_build_dir = None
        self.md_build_process = None
        self.md_build_logfile = None
        self.parallel = None
        self._config_after_init: dict[str, Any] = {}
        self._primary_config_path: Path | None = None
        self._summary_cache: dict[str, dict[str, str]] | None = None
        self._loaded_summary_cache_path: Path | None = None
        self._generated_llms_full_path: Path | None = None
        # nested llms.txt indexes, computed once per build for the discovery
        # metadata of all pages
        self._llms_txt_index_paths: set[PurePosixPath] | None = None

    def setup(self):
        """Set up the extension."""
        tags = getattr(self.app, "tags", None)
        if tags is None or not tags.has("sphinx_llm_markdown"):
            self.app.connect(
                "config-inited",
                self._snapshot_env_config,
                priority=CONFIG_SNAPSHOT_PRIORITY,
            )
        self.app.connect("builder-inited", self.build_llms_txt)

    def _snapshot_env_config(self, app: Sphinx, config) -> None:
        """Record env-rebuild config values as loaded from conf.py."""
        self._config_after_init = {}
        for name, value in _env_config_values(config).items():
            try:
                self._config_after_init[name] = copy.deepcopy(value)
            except Exception:
                continue

    def _changed_env_config(self) -> dict[str, Any]:
        """Return serializable env-rebuild values changed since conf.py was loaded.

        HTML themes and other builder-specific extensions may set env-rebuild
        options at ``builder-inited`` (for example nvidia-sphinx-theme sets
        ``toc_object_entries_show_parents``). The Markdown sub-build reloads
        conf.py without them, so Sphinx would see changed configuration and
        discard the shared doctree cache. Diffing against ``config-inited``
        preserves options that ``conf.py`` deliberately computes differently
        when the ``sphinx_llm_markdown`` tag is set.
        """
        changed = {}
        for name, value in _env_config_values(self.app.config).items():
            if name == "extensions":
                continue
            if name in self._config_after_init:
                try:
                    if self._config_after_init[name] == value:
                        continue
                except Exception:
                    pass
            try:
                _encode_primary_config_value(value)
            except TypeError:
                continue
            changed[name] = value
        return changed

    def _write_primary_config(self) -> Path | None:
        """Write changed env-rebuild values for a doctree-sharing sub-build."""
        changed = self._changed_env_config()
        if not changed:
            return None
        logger.info(
            "Passing config changed after conf.py to the markdown build so it "
            "can reuse doctrees: %s",
            ", ".join(sorted(changed)),
        )
        path = self.md_build_dir / PRIMARY_CONFIG_FILENAME
        path.write_text(_dump_primary_config(changed), encoding="utf-8")
        return path

    def add_discovery_metadata(
        self,
        app: Sphinx,
        pagename: str,
        templatename: str,
        context: dict[str, Any],
        doctree: docutils.nodes.document | None,
    ) -> None:
        """Advertise the canonical Markdown page and its covering llms.txt."""
        if pagename not in app.env.found_docs:
            return

        targets, canonical_layout = self._target_paths_for_docname(pagename)
        page_uri = app.builder.get_target_uri(pagename)
        markdown_href = html.escape(
            relative_uri(
                page_uri,
                targets[canonical_layout].relative_to(self.outdir).as_posix(),
            ),
            quote=True,
        )
        if self._llms_txt_index_paths is None and getattr(
            app.config, "llms_txt_nested_enabled", True
        ):
            self._llms_txt_index_paths = _get_llms_txt_index_paths(app)
        llms_txt_path = get_llms_txt_index_path(
            app, pagename, self._llms_txt_index_paths
        )
        llms_txt_href = html.escape(
            relative_uri(page_uri, llms_txt_path.as_posix()), quote=True
        )
        context["metatags"] = context.get("metatags", "") + (
            f'\n<link rel="alternate" type="text/markdown" '
            f'href="{markdown_href}">'
            f'\n<link rel="describedby" href="{llms_txt_href}">'
        )

    def _reset_llms_txt_index_paths(self, app: Sphinx, env: BuildEnvironment) -> None:
        """Recompute the nested indexes once the documents of a build are known."""
        self._llms_txt_index_paths = None

    def build_llms_txt(self, app: Sphinx):
        """Generate markdown files using sphinx_markdown_builder and concatenate them into llms.txt."""
        if not getattr(self.app.config, "llms_txt_enabled", True):
            logger.info(
                "llms.txt generation is disabled (llms_txt_enabled=False), skipping..."
            )
            return

        self.outdir = Path(app.builder.outdir)
        self.md_build_dir = self.outdir / "_markdown_build"
        self.parallel = getattr(self.app.config, "llms_txt_build_parallel", True)
        self.markdown_docinfo = getattr(
            self.app.config, "llms_txt_markdown_docinfo", False
        )
        configured_suffix_mode = getattr(
            self.app.config, "llms_txt_suffix_mode", "auto"
        )
        self.suffix_mode = normalize_suffix_mode(configured_suffix_mode)
        if configured_suffix_mode in DEPRECATED_SUFFIX_MODES:
            logger.info(
                "llms_txt_suffix_mode=%r is deprecated; use %r instead",
                configured_suffix_mode,
                DEPRECATED_SUFFIX_MODES[configured_suffix_mode],
            )

        if app.builder and app.builder.name == "markdown":
            return

        if not app.builder or app.builder.name not in ["html", "dirhtml"]:
            logger.info(
                "llms.txt generation only works with HTML builders (html or dirhtml), skipping..."
            )
            return

        self.app.connect("env-updated", self._reset_llms_txt_index_paths)
        self.app.connect("html-page-context", self.add_discovery_metadata)

        # Start the markdown builder subproces in the background
        if self.parallel:
            self.build_markdown_files()
        else:
            logger.info(
                "Option llms_txt_build_parallel is set to False, will build markdown files after the primary build is finished"
            )
            self.app.connect("build-finished", self.build_markdown_files, priority=100)
        # Once the primary build is finished, combine the markdown files
        self.app.connect("build-finished", self.combine_builds, priority=101)

    def combine_builds(self, app: Sphinx, exception: Exception | None):
        """Combine the markdown files into llms-full.txt and llms.txt and merge the build outputs together."""
        if exception:
            logger.warning("Skipping build combination due to build error")
            try:
                # Don't leave a markdown build subprocess behind (parallel mode).
                if self.md_build_process and self.md_build_process.poll() is None:
                    logger.info("Terminating markdown build subprocess...")
                    self.md_build_process.terminate()
                    try:
                        self.md_build_process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        logger.warning(
                            "Markdown build subprocess did not exit after terminate(); "
                            "killing it"
                        )
                        self.md_build_process.kill()
                        self.md_build_process.wait()
            finally:
                if self.md_build_dir and self.md_build_dir.exists():
                    shutil.rmtree(self.md_build_dir)
            return

        if not self.md_build_process:
            logger.warning(
                "Markdown build process not found, skipping build output combination"
            )
            return

        if self.md_build_process.poll() is None:
            logger.info("Waiting for markdown build subprocess to finish...")
            self.md_build_process.wait()
            logger.info("Markdown build subprocess finished")

        remaining_log, relayed_warning_count = self._relay_unknown_node_warnings()
        if (
            relayed_warning_count
            and self.app.warningiserror
            and hasattr(logging, "skip_warningiserror")
        ):
            # Sphinx 5-7 normally raise on the first warning, even during
            # build-finished.  The relay defers that fail-fast behavior so all
            # child diagnostics are emitted and combination can clean up, then
            # records the warnings-as-errors result explicitly.
            self.app.statuscode = 1
        try:
            if self.md_build_process.returncode != 0:
                logger.error(
                    f"Markdown build subprocess failed with return code {self.md_build_process.returncode},"
                )
                if remaining_log.strip():
                    logger.error(remaining_log)
                return

            # Copy markdown files to the main output directory
            self.copy_markdown_files()

            # Concatenate all markdown files into llms-full.txt
            self._generated_llms_full_path = None
            if getattr(self.app.config, "llms_txt_full_build", False):
                self._generated_llms_full_path = self.build_llms_full_txt()

            # Create llms.txt from a custom source or the generated sitemap
            custom_sitemap = getattr(self.app.config, "llms_txt_override_source", "")
            nested_enabled = getattr(self.app.config, "llms_txt_nested_enabled", True)
            sorted_sitemap_files = self._sorted_sitemap_files(
                self.generated_markdown_files
            )
            if custom_sitemap:
                self.build_custom_llms_txt()
            else:
                self.create_sitemap(sorted_sitemap_files)
            if nested_enabled:
                self.create_nested_sitemaps(sorted_sitemap_files)
        finally:
            # Clean up temporary build directory
            if self.md_build_dir.exists():
                shutil.rmtree(self.md_build_dir)

    def _relay_unknown_node_warnings(self) -> tuple[str, int]:
        """Relay child unknown-node warnings and return all other log output."""
        with open(
            self.md_build_logfile.name, encoding="utf-8", errors="replace"
        ) as logfile:
            lines = logfile.read().splitlines()

        remaining_lines = []
        relayed_warning_count = 0
        skip_warningiserror = getattr(logging, "skip_warningiserror", None)
        warning_context = (
            skip_warningiserror()
            if skip_warningiserror and self.app.warningiserror
            else nullcontext()
        )
        with warning_context:
            for line in lines:
                match = UNKNOWN_NODE_WARNING_PATTERN.match(line)
                if match is None:
                    remaining_lines.append(line)
                    continue

                source = match.group("source")
                line_number = match.group("line")
                # A tuple is interpreted as ``(docname, line)`` by Sphinx, but
                # the subprocess reports a source path.  Keep the already-
                # resolved location as a string so Sphinx does not append the
                # source suffix.
                location = f"{source}:{line_number or ''}" if source else None
                logger.warning(match.group("message"), location=location)
                relayed_warning_count += 1

        return "\n".join(remaining_lines), relayed_warning_count

    def build_markdown_files(
        self, app: Sphinx | None = None, exception: Exception | None = None
    ):
        """Start the markdown sub-build unless the primary build failed."""
        if exception is not None:
            logger.info("Skipping markdown build because the primary build failed")
            return

        # Create temporary markdown build directory
        self.md_build_dir.mkdir(exist_ok=True)
        self.md_build_logfile = tempfile.NamedTemporaryFile(
            mode="w", delete=False, prefix="sphinx_llm_output_", suffix=".log"
        )
        try:
            # Build markdown files using the sphinx-llm markdown builder.
            # The configuration directory is passed explicitly as it does not
            # necessarily live in the source directory (sphinx-build -c option).
            sphinx_build_cmd = [
                sys.executable,
                "-m",
                "sphinx",
                "-b",
                SphinxLlmMarkdownBuilder.name,
                "-t",
                "sphinx_llm_markdown",
                "-c",
                str(self.app.confdir),
                str(self.app.srcdir),
                str(self.md_build_dir),
            ]

            # Forward custom tags, but let the Markdown builder set its own
            # builder, format, and audience tags. Forwarding HTML's dynamic
            # tags would select human-only content in the Markdown build.
            builder_tags = {
                self.app.builder.name,
                self.app.builder.format,
                f"builder_{self.app.builder.name}",
                f"format_{self.app.builder.format}",
            }
            for tag in self.app.tags:
                if tag not in builder_tags and tag not in {"human", "agent"}:
                    sphinx_build_cmd += ["-t", tag]

            # Preserve command-line configuration overrides from the primary
            # build. Without forwarding these, the markdown sub-build reloads
            # conf.py defaults and can behave differently from the HTML build.
            for name, value in self.app.config.overrides.items():
                if name == EXTRA_BODY_CONFIG:
                    # Forwarded below as the resolved value.
                    continue
                if isinstance(value, bool):
                    value = "1" if value else "0"
                sphinx_build_cmd += ["-D", f"{name}={value}"]

            # Sphinx consumes the extensions override before storing the other
            # overrides. Forward the effective list explicitly so extensions
            # enabled with -D are also available to the Markdown subprocess.
            sphinx_build_cmd += [
                "-D",
                f"extensions={','.join(self.app.config.extensions)}",
            ]

            # Include project/version metadata only when explicitly enabled.
            sphinx_build_cmd += [
                "-D",
                f"markdown_docinfo={'1' if getattr(self, 'markdown_docinfo', False) else '0'}",
            ]

            # Sequential builds can reuse the primary doctrees unless disabled
            # for builder-specific read transforms. Parallel builds must always
            # use Sphinx's default cache under the temporary Markdown output.
            self._primary_config_path = None
            if not self.parallel and getattr(
                self.app.config, "llms_txt_reuse_doctrees", True
            ):
                sphinx_build_cmd.append("-d")
                sphinx_build_cmd.append(str(self.app.doctreedir))
                try:
                    self._primary_config_path = self._write_primary_config()
                except Exception as exc:
                    # The sub-build still works; it may just re-read sources.
                    logger.warning(
                        f"Could not pass primary build config to the markdown build: {exc}"
                    )

            logger.info(
                f"Spawning additional sphinx subprocess to build markdown files for llms.txt: {' '.join(sphinx_build_cmd)}"
            )
            try:
                logger.info(
                    f"Subprocess output available at: {self.md_build_logfile.name}"
                )

                with self.md_build_logfile:
                    self.md_build_process = subprocess.Popen(
                        sphinx_build_cmd,
                        stdout=self.md_build_logfile,
                        stderr=self.md_build_logfile,
                        env=self._markdown_build_environment(),
                    )
            except Exception as exc:
                logger.error(f"Failed to run sphinx-build subprocess: {exc}")
        except Exception as e:
            logger.error(f"Failed to generate markdown files: {e}")

    def _get_target_paths(
        self, md_file: Path
    ) -> tuple[dict[MarkdownLayout, Path], MarkdownLayout]:
        """Determine target file locations for a Markdown build output."""
        rel_path = md_file.relative_to(self.md_build_dir)
        return self._target_paths_for_docname(rel_path.with_suffix("").as_posix())

    def _is_excluded(self, docname: str) -> bool:
        """Check whether a document is excluded from llms.txt and llms-full.txt."""
        return any(
            patmatch(docname, pattern)
            for pattern in _validated_exclude_patterns(self.app)
        )

    def copy_markdown_files(self):
        """Copy markdown files from build directory to output directory."""
        md_files = sorted(self.md_build_dir.rglob("*.md"))
        self.generated_markdown_files = []
        self._docname_by_output_file = {}
        num_excluded = 0
        self._markdown_file_by_docname = {}
        link_targets_path = self.md_build_dir / LINK_TARGETS_FILENAME
        self._link_target_by_token = json.loads(
            link_targets_path.read_text(encoding="utf-8")
        )

        plans = []
        target_owners: dict[Path, tuple[str, MarkdownLayout]] = {}
        for md_file in md_files:
            target_files, primary_layout = self._get_target_paths(md_file)
            docname = self._get_docname_from_md_file(md_file)
            self._markdown_file_by_docname[docname] = md_file
            plans.append((md_file, docname, target_files, primary_layout))
            for layout, target_file in target_files.items():
                owner = target_owners.get(target_file)
                if owner is not None:
                    owner_docname, owner_layout = owner
                    relative_target = target_file.relative_to(self.outdir).as_posix()
                    raise ExtensionError(
                        f"Documents {owner_docname!r} ({owner_layout.value}) and "
                        f"{docname!r} ({layout.value}) resolve to the same published "
                        f"Markdown path {relative_target!r}"
                    )
                target_owners[target_file] = (docname, layout)

        for md_file, docname, target_files, primary_layout in plans:
            primary_target = target_files[primary_layout]
            content = md_file.read_text(encoding="utf-8")

            # Write the file with links for its published location.
            for layout, target_file in target_files.items():
                target_file.parent.mkdir(parents=True, exist_ok=True)
                target_file.write_text(
                    self._materialize_links(
                        content,
                        source_docname=docname,
                        source_target=target_file,
                        target_layout=layout,
                    ),
                    encoding="utf-8",
                )

            # Documents matching one of the llms_txt_exclude patterns still
            # get their individual markdown files (copied above) but are left
            # out of llms.txt and llms-full.txt.
            if self._is_excluded(docname):
                num_excluded += 1
                continue

            # Only add the primary target to avoid duplicates in llms-full.txt
            self.generated_markdown_files.append(primary_target)
            self._docname_by_output_file[primary_target] = docname

        logger.info(f"Generated {len(self.generated_markdown_files)} context files")
        if num_excluded:
            logger.info(
                f"Excluded {num_excluded} documents from llms.txt and llms-full.txt"
            )

    def _target_paths_for_docname(
        self, docname: str
    ) -> tuple[dict[MarkdownLayout, Path], MarkdownLayout]:
        builder_name = self.app.builder.name if self.app.builder else "html"
        return resolve_markdown_targets(
            builder_name, docname, self.suffix_mode, self.outdir
        )

    def _markdown_http_base(self) -> str:
        # setup() registers markdown_http_base when sphinx_markdown_builder is
        # not loaded, so the effective value includes command-line overrides.
        return (getattr(self.app.config, "markdown_http_base", "") or "").rstrip("/")

    def _materialize_links(
        self,
        content: str,
        source_docname: str,
        source_target: Path | None,
        target_layout: MarkdownLayout | None,
    ) -> str:
        """Resolve document link tokens for one published location."""

        def replace_link(match: re.Match) -> str:
            token = match.group(0)
            link_target = self._link_target_by_token.get(token)
            if link_target is None:
                return token

            target_docname = link_target["docname"]
            fragment = link_target["fragment"]
            if (
                source_target is not None
                and target_docname == source_docname
                and fragment
            ):
                return f"#{fragment}"

            target_files, primary_layout = self._target_paths_for_docname(
                target_docname
            )
            selected_layout = target_layout or primary_layout
            target_file = target_files.get(
                selected_layout, target_files[primary_layout]
            )
            relative_target = target_file.relative_to(self.outdir).as_posix()
            http_base = self._markdown_http_base()
            if http_base:
                uri = f"{http_base}/{relative_target}"
            elif source_target is None:
                uri = relative_target
            else:
                source_dir = source_target.parent.relative_to(self.outdir).as_posix()
                uri = posixpath.relpath(relative_target, start=source_dir or ".")

            if fragment:
                uri = f"{uri}#{fragment}"
            return uri

        return LINK_TOKEN_PATTERN.sub(replace_link, content)

    def build_llms_full_txt(self) -> Path:
        # Concatenate all markdown files into llms-full.txt
        llms_txt_path = self.outdir / "llms-full.txt"
        with open(llms_txt_path, "w", encoding="utf-8") as llms_txt:
            # Sort files to ensure index.html.md comes first
            sorted_files = self._sorted_sitemap_files(self.generated_markdown_files)

            for md_file in sorted_files:
                docname = self._docname_by_output_file[md_file]
                content = self._markdown_file_by_docname[docname].read_text(
                    encoding="utf-8"
                )
                content = self._materialize_links(
                    content,
                    source_docname=docname,
                    source_target=None,
                    target_layout=None,
                )
                relative_path = md_file.relative_to(self.outdir).as_posix()
                llms_txt.write(f"# {relative_path}\n\n")
                llms_txt.write(content)
                llms_txt.write("\n\n")
        logger.info(f"Concatenated full context into: {llms_txt_path}")
        return llms_txt_path

    def build_custom_llms_txt(self):
        """Write a configured rendered source document to llms.txt."""
        configured_source = str(self.app.config.llms_txt_override_source)
        normalized_source = configured_source.replace("\\", "/").removeprefix("./")
        candidate_docnames = [normalized_source]
        without_suffix = str(Path(normalized_source).with_suffix(""))
        if without_suffix != normalized_source:
            candidate_docnames.append(without_suffix)

        docname = next(
            (
                candidate
                for candidate in candidate_docnames
                if candidate in self._markdown_file_by_docname
            ),
            None,
        )
        if docname is None:
            raise ExtensionError(
                f"llms_txt_override_source {configured_source!r} did not match a rendered "
                "Sphinx document"
            )
        if self._is_excluded(docname):
            raise ExtensionError(
                f"llms_txt_override_source {configured_source!r} matches "
                "llms_txt_exclude"
            )

        source_file = self._markdown_file_by_docname[docname]
        content = source_file.read_text(encoding="utf-8")
        _, primary_layout = self._target_paths_for_docname(docname)
        llms_txt_path = self.outdir / "llms.txt"
        llms_txt_path.write_text(
            self._materialize_links(
                content,
                source_docname=docname,
                source_target=llms_txt_path,
                target_layout=primary_layout,
            ),
            encoding="utf-8",
        )
        logger.info(
            "Created llms.txt from configured source document: %s", configured_source
        )

    def get_project_description(self) -> str:
        """Get the description of the project."""
        project_title = getattr(self.app.config, "project", "Documentation")
        if (
            hasattr(self.app.config, "llms_txt_description")
            and self.app.config.llms_txt_description
        ):
            return self.app.config.llms_txt_description

        try:
            # pyproject.toml's description is the Summary field. The Description
            # field is the long description, usually the whole README.
            meta_description = metadata(project_title).get("Summary")
            if meta_description:
                return meta_description
        except PackageNotFoundError:
            pass

        if hasattr(self.app.config, "html_title") and self.app.config.html_title:
            return self.app.config.html_title

        return f"Documentation for {project_title}"

    def _sorted_sitemap_files(self, files: Iterable[Path]) -> list[Path]:
        """Sort a sitemap subset by the global toctree and orphan order."""
        toctree_order = {
            docname: index
            for index, docname in enumerate(self.app.env.collect_relations())
        }
        return sorted(
            files,
            key=lambda path: (
                toctree_order.get(
                    self._docname_by_output_file[path], len(toctree_order)
                ),
                self._docname_by_output_file[path],
            ),
        )

    def _sitemap_url(self, md_file: Path, llms_txt_path: Path) -> str:
        """Return a canonical Markdown target URL from one sitemap location."""
        relative_target = md_file.relative_to(self.outdir).as_posix()
        http_base = self._markdown_http_base()
        if http_base:
            return f"{http_base}/{quote(relative_target, safe='/')}"
        index_directory = llms_txt_path.parent.relative_to(self.outdir).as_posix()
        relative_url = posixpath.relpath(relative_target, start=index_directory or ".")
        return quote(relative_url, safe="/")

    def _top_level_sitemap_url(self, llms_txt_path: Path) -> str:
        """Return the top-level index URL from a nested sitemap location."""
        http_base = self._markdown_http_base()
        if http_base:
            return f"{http_base}/llms.txt"
        index_directory = llms_txt_path.parent.relative_to(self.outdir).as_posix()
        return posixpath.relpath("llms.txt", start=index_directory or ".")

    def _write_sitemap(
        self,
        llms_txt_path: Path,
        files: Iterable[Path],
        *,
        subsection: bool = False,
    ) -> None:
        """Write the common page listing for one Markdown sitemap."""
        llms_txt_path.parent.mkdir(parents=True, exist_ok=True)
        with open(llms_txt_path, "w", encoding="utf-8") as sitemap:
            project_title = getattr(self.app.config, "project", "Documentation")
            sitemap.write(f"# {project_title}\n\n")

            for line in self.get_project_description().strip().split("\n"):
                sitemap.write(f"> {line}\n")
            sitemap.write("\n")

            details = getattr(self.app.config, "llms_txt_details", "").strip()
            if details:
                sitemap.write(f"{details}\n\n")

            if hasattr(self.app.config, "copyright") and self.app.config.copyright:
                sitemap.write(f"{self.app.config.copyright}\n\n")

            pages_heading = "Pages in this subsection" if subsection else "Pages"
            sitemap.write(f"## {pages_heading}\n\n")
            for md_file in files:
                title = self.extract_title_from_markdown(md_file)
                url = self._sitemap_url(md_file, llms_txt_path)
                sitemap.write(
                    _serialize_sitemap_entry(
                        title, url, self.get_page_description(md_file)
                    )
                    + "\n"
                )
            if subsection:
                top_level_url = self._top_level_sitemap_url(llms_txt_path)
                sitemap.write(
                    "\n## Optional\n\n"
                    + _serialize_sitemap_entry(
                        "Top-level llms.txt",
                        top_level_url,
                        "Complete documentation index.",
                    )
                    + "\n"
                )

    def create_sitemap(self, files: Iterable[Path] | None = None) -> None:
        """Create the root Markdown sitemap in ``llms.txt``."""
        llms_txt_path = self.outdir / "llms.txt"
        if files is None:
            files = self._sorted_sitemap_files(self.generated_markdown_files)
        self._write_sitemap(llms_txt_path, files)
        # List llms-full.txt only when this build generated the file. Custom root
        # indexes do not call this method and therefore remain unmodified.
        if (
            self._generated_llms_full_path is not None
            and self._generated_llms_full_path.is_file()
        ):
            http_base = self._markdown_http_base()
            full_url = f"{http_base}/llms-full.txt" if http_base else "llms-full.txt"
            with open(llms_txt_path, "a", encoding="utf-8") as sitemap:
                sitemap.write(
                    "\n## Optional\n\n"
                    + _serialize_sitemap_entry(
                        "llms-full.txt",
                        full_url,
                        "Complete documentation in a single file.",
                    )
                    + "\n"
                )
        logger.info(f"Created llms.txt sitemap: {llms_txt_path}")

    def create_nested_sitemaps(self, files: Iterable[Path] | None = None) -> None:
        """Create scoped indexes below the HTML build root."""
        if files is None:
            files = self._sorted_sitemap_files(self.generated_markdown_files)
        files_by_scope: dict[PurePosixPath, list[Path]] = {}
        for md_file in files:
            page_directory = _published_html_path(
                self.app, self._docname_by_output_file[md_file]
            ).parent
            for scope in (page_directory, *page_directory.parents):
                if scope == PurePosixPath("."):
                    break
                files_by_scope.setdefault(scope, []).append(md_file)

        for scope in sorted(files_by_scope, key=lambda path: path.parts):
            output_path = self.outdir.joinpath(*scope.parts, "llms.txt")
            self._write_sitemap(output_path, files_by_scope[scope], subsection=True)
            logger.info(f"Created nested llms.txt sitemap: {output_path}")

    def extract_title_from_markdown(self, md_file: Path) -> str:
        """Extract the title from a markdown file."""
        try:
            with open(md_file, encoding="utf-8") as f:
                content = f.read()
                lines = content.split("\n")

                # Look for the first heading (starts with #)
                for line in lines:
                    line = line.strip()
                    if line.startswith("#"):
                        title = line.lstrip("#").strip()
                        return title

                # If no heading found, try to get title from filename
                base_name = md_file.stem.replace(".html", "")
                if base_name == "index":
                    return "Home"
                return base_name.replace("_", " ").title()
        except Exception:
            # Fallback to filename without extension
            base_name = md_file.stem.replace(".html", "")
            if base_name == "index":
                return "Home"
            return base_name.replace("_", " ").title()

    def _get_docname_from_md_file(self, md_file: Path) -> str:
        """Return the Sphinx docname for a markdown build output file."""
        rel_path = md_file.relative_to(self.md_build_dir)
        return rel_path.with_suffix("").as_posix()

    def get_page_description(self, md_file: Path) -> str:
        """Get a brief description of the page content.

        If the source page defines an ``html_meta`` description (via
        ``.. meta:: :description:`` in rST or ``html_meta:`` frontmatter in
        MyST), that value is used.  Otherwise the first 100 characters of the
        first meaningful paragraph in the generated markdown are returned.
        """
        docname = self._docname_by_output_file.get(md_file, "")
        if docname:
            try:
                doctree = self.app.env.get_doctree(docname)
                meta_type = getattr(
                    docutils.nodes, "meta", lambda node: node.tagname == "meta"
                )
                for node in _findall(doctree, meta_type):
                    content = node.get("content")
                    if (
                        node.get("name") == "description"
                        and isinstance(content, str)
                        and content.strip()
                    ):
                        return content.strip()
            except Exception:
                logger.exception(
                    "Failed to read html_meta description from doctree for '%s'; "
                    "falling back to content-based description",
                    docname,
                )

        if docname and self._summary_enabled():
            return self.generate_page_summary(docname, md_file)

        return self.extract_description_from_markdown(md_file)

    def _configured_summary_value(
        self, config_name: str, env_name: str, default: Any
    ) -> Any:
        """Resolve one option as ``-D``, environment, conf.py, then default."""
        config = self.app.config
        if config_name in getattr(config, "overrides", {}):
            return getattr(config, config_name)
        if env_name in os.environ:
            return os.environ[env_name]
        return getattr(config, config_name, default)

    @staticmethod
    def _parse_summary_bool(value: Any, env_name: str) -> bool:
        """Parse a bool from Sphinx or an environment variable."""
        if isinstance(value, bool):
            return value
        normalized = str(value).strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off", ""}:
            return False
        raise ExtensionError(
            f"{env_name} must be a boolean value such as 1, 0, true, or false"
        )

    @staticmethod
    def _parse_summary_positive_int(value: Any, env_name: str) -> int:
        """Parse a positive integer summary setting."""
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = 0
        if parsed <= 0:
            raise ExtensionError(f"{env_name} must be a positive integer")
        return parsed

    @staticmethod
    def _parse_summary_extra_body(value: Any, env_name: str) -> dict[str, Any]:
        """Parse a JSON object of request-body fields for the provider."""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = None
        if not isinstance(value, Mapping):
            raise ExtensionError(f"{env_name} must be a JSON object")
        try:
            # Round-trip to reject values the request cannot serialize.
            return json.loads(json.dumps(dict(value), sort_keys=True))
        except (TypeError, ValueError):
            raise ExtensionError(f"{env_name} must be a JSON object") from None

    def _markdown_build_environment(self) -> dict[str, str]:
        """Return the Markdown subprocess environment.

        Sphinx folds ``-D name.key=value`` dictionary overrides into the
        configuration instead of keeping them as overrides, so they cannot be
        forwarded with ``-D``. Pass the resolved request body through the
        environment variable, which the subprocess resolves before conf.py.
        This also applies with generation disabled, because docref still looks
        up and prunes cached summaries keyed on the request body.
        """
        environment = os.environ.copy()
        environment.pop(PRIMARY_CONFIG_ENV, None)
        if self._primary_config_path is not None:
            environment[PRIMARY_CONFIG_ENV] = str(self._primary_config_path)
        try:
            extra_body = self._get_summary_extra_body()
        except ExtensionError:
            # Leave invalid values for the subprocess to report when used.
            return environment
        environment[EXTRA_BODY_ENV] = json.dumps(extra_body, sort_keys=True)
        return environment

    def _get_summary_extra_body(self) -> dict[str, Any]:
        """Resolve the request-body fields; a blank value counts as unset."""
        value = self._configured_summary_value(
            EXTRA_BODY_CONFIG, EXTRA_BODY_ENV, DEFAULT_EXTRA_BODY
        )
        if isinstance(value, str) and not value.strip():
            value = getattr(self.app.config, EXTRA_BODY_CONFIG, DEFAULT_EXTRA_BODY)
        if isinstance(value, str) and not value.strip():
            value = DEFAULT_EXTRA_BODY
        return self._parse_summary_extra_body(value, EXTRA_BODY_ENV)

    def _summary_enabled(self) -> bool:
        """Return whether page summaries are explicitly enabled."""
        env_name = "SPHINX_LLM_SUMMARY_ENABLED"
        value = self._configured_summary_value(
            "llms_txt_summary_enabled", env_name, False
        )
        return self._parse_summary_bool(value, env_name)

    def _get_summary_options(self) -> SummaryOptions:
        """Return validated effective page-summary configuration."""
        provider = str(
            self._configured_summary_value(
                "llms_txt_summary_provider",
                "SPHINX_LLM_SUMMARY_PROVIDER",
                "openai-compatible",
            )
        ).strip()
        if provider != "openai-compatible":
            raise ExtensionError(
                "Invalid llms.txt summary provider "
                f"{provider!r}; only 'openai-compatible' is supported"
            )

        model = str(
            self._configured_summary_value(
                "llms_txt_summary_model", "SPHINX_LLM_SUMMARY_MODEL", ""
            )
        ).strip()
        base_url = str(
            self._configured_summary_value(
                "llms_txt_summary_base_url", "SPHINX_LLM_SUMMARY_BASE_URL", ""
            )
        ).strip()
        api_key_env = str(
            self._configured_summary_value(
                "llms_txt_summary_api_key_env",
                "SPHINX_LLM_SUMMARY_API_KEY_ENV",
                DEFAULT_API_KEY_ENV,
            )
        ).strip()
        allow_insecure_auth_env = "SPHINX_LLM_SUMMARY_ALLOW_INSECURE_AUTH"
        allow_insecure_auth = self._parse_summary_bool(
            self._configured_summary_value(
                "llms_txt_summary_allow_insecure_auth",
                allow_insecure_auth_env,
                False,
            ),
            allow_insecure_auth_env,
        )
        max_input_env = "SPHINX_LLM_SUMMARY_MAX_INPUT_CHARS"
        max_input_chars = self._parse_summary_positive_int(
            self._configured_summary_value(
                "llms_txt_summary_max_input_chars", max_input_env, 12_000
            ),
            max_input_env,
        )
        timeout_env = "SPHINX_LLM_SUMMARY_TIMEOUT"
        timeout = self._parse_summary_positive_int(
            self._configured_summary_value("llms_txt_summary_timeout", timeout_env, 60),
            timeout_env,
        )
        cache_path = str(
            self._configured_summary_value(
                "llms_txt_summary_cache_path",
                "SPHINX_LLM_SUMMARY_CACHE_PATH",
                "",
            )
        ).strip()
        extra_body = self._get_summary_extra_body()
        return SummaryOptions(
            enabled=self._summary_enabled(),
            provider=provider,
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            allow_insecure_auth=allow_insecure_auth,
            max_input_chars=max_input_chars,
            timeout=timeout,
            cache_path=cache_path,
            extra_body=extra_body,
        )

    @property
    def _summary_cache_path(self) -> Path:
        """Return the configured cache path, defaulting under the doctree dir."""
        configured = self._get_summary_options().cache_path
        if not configured:
            return Path(self.app.doctreedir) / "sphinx-llm-page-summaries.json"
        path = Path(configured)
        if not path.is_absolute():
            path = Path(self.app.confdir) / path
        return path

    def _load_summary_cache(self) -> dict[str, dict[str, str]]:
        """Load the versioned cache, recovering from bad or old files."""
        cache_path = self._summary_cache_path
        if (
            self._summary_cache is not None
            and self._loaded_summary_cache_path == cache_path
        ):
            return self._summary_cache

        self._summary_cache = {}
        self._loaded_summary_cache_path = cache_path
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(payload, dict)
                and payload.get("version") == SUMMARY_CACHE_VERSION
                and isinstance(payload.get("summaries"), dict)
            ):
                self._summary_cache = payload["summaries"]
            else:
                logger.warning(
                    "Ignoring incompatible llms.txt page summary cache at %s",
                    cache_path,
                )
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError):
            logger.warning(
                "Could not read the llms.txt page summary cache at %s; "
                "summaries will be regenerated",
                cache_path,
            )
        return self._summary_cache

    def _save_summary_cache(self) -> None:
        """Atomically persist the page-summary cache."""
        cache_path = self._summary_cache_path
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": SUMMARY_CACHE_VERSION,
            "summaries": self._load_summary_cache(),
        }
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=cache_path.parent,
                prefix=f".{cache_path.name}.",
                delete=False,
            ) as cache_file:
                temporary_path = Path(cache_file.name)
                json.dump(payload, cache_file, indent=2, sort_keys=True)
            temporary_path.replace(cache_path)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()

    @staticmethod
    def _summary_fingerprint(
        markdown: str,
        options: SummaryOptions,
        prompt_version: int,
    ) -> str:
        """Hash complete Markdown and all non-secret generation parameters."""
        settings = {
            "allow_insecure_auth": options.allow_insecure_auth,
            "base_url": options.base_url,
            "max_input_chars": options.max_input_chars,
            "model": options.model,
            "prompt_version": prompt_version,
            "provider": options.provider,
            "timeout": options.timeout,
        }
        if options.extra_body == DEFAULT_EXTRA_BODY:
            # Keep fingerprints from before extra_body was configurable valid.
            settings["reasoning_effort"] = DEFAULT_REASONING_EFFORT
        else:
            settings["extra_body"] = options.extra_body
        fingerprint_input = json.dumps(settings, sort_keys=True) + "\0" + markdown
        return hashlib.sha256(fingerprint_input.encode()).hexdigest()

    def generate_page_summary(self, docname: str, md_file: Path) -> str:
        """Generate or retrieve a cached summary from final Markdown."""
        options = self._get_summary_options()
        if not options.model:
            raise ExtensionError(
                "No llms.txt summary model is configured; set "
                "llms_txt_summary_model or SPHINX_LLM_SUMMARY_MODEL"
            )

        # These helpers do not import the optional OpenAI dependency. Importing
        # them only after opt-in keeps normal builds isolated from provider code.
        from .summary import (
            SUMMARY_PROMPT_VERSION,
            InsecureEndpointError,
            MalformedSummaryResponseError,
            MissingGenerationDependenciesError,
        )

        markdown = md_file.read_text(encoding="utf-8")
        fingerprint = self._summary_fingerprint(
            markdown,
            options,
            SUMMARY_PROMPT_VERSION,
        )
        cache = self._load_summary_cache()
        record = cache.get(docname)
        if (
            isinstance(record, dict)
            and record.get("fingerprint") == fingerprint
            and isinstance(record.get("summary"), str)
            and record["summary"].strip()
        ):
            return record["summary"]

        if options.api_key_env and not os.environ.get(options.api_key_env):
            raise ExtensionError(
                "No llms.txt summary API key is configured; set the environment "
                f"variable named by llms_txt_summary_api_key_env ({options.api_key_env!r})"
            )

        logger.info(
            "Generating llms.txt summary for '%s' with %s at %s",
            docname,
            options.model,
            options.base_url or "the default OpenAI endpoint",
        )
        try:
            # Imported only for an enabled cache miss, keeping normal builds free
            # of the optional provider dependency.
            from openai import APIError

            from .summary import summarize_text

            summary = " ".join(
                summarize_text(
                    markdown[: options.max_input_chars],
                    options.model,
                    base_url=options.base_url,
                    api_key_env=options.api_key_env,
                    # Every request-body setting comes from extra_body.
                    reasoning_effort="",
                    timeout=options.timeout,
                    use_environment_defaults=False,
                    allow_insecure_auth=options.allow_insecure_auth,
                    extra_body=options.extra_body,
                ).split()
            )
        except ImportError:
            raise ExtensionError(
                "LLM summarization requires the optional generation dependencies. "
                "Install them with 'pip install sphinx-llm[gen]'."
            ) from None
        except MissingGenerationDependenciesError:
            raise ExtensionError(
                "LLM summarization requires the optional generation dependencies. "
                "Install them with 'pip install sphinx-llm[gen]'."
            ) from None
        except MalformedSummaryResponseError:
            raise ExtensionError(
                "The OpenAI-compatible endpoint returned a malformed or empty "
                f"summary for document {docname!r}"
            ) from None
        except InsecureEndpointError:
            raise ExtensionError(
                "Refusing to send the llms.txt summary API key to a non-loopback "
                f"endpoint over plain HTTP for document {docname!r}; use HTTPS or "
                "a loopback URL, or explicitly set "
                "llms_txt_summary_allow_insecure_auth=True or "
                "SPHINX_LLM_SUMMARY_ALLOW_INSECURE_AUTH=1"
            ) from None
        except ExtensionError:
            raise ExtensionError(
                f"Failed to generate an llms.txt summary for document {docname!r}; "
                "check the provider configuration and credentials"
            ) from None
        except APIError:
            raise ExtensionError(
                f"Failed to generate an llms.txt summary for document {docname!r}; "
                "check the provider configuration and credentials"
            ) from None
        if not summary:
            raise ExtensionError(
                f"The provider returned an empty llms.txt summary for document {docname!r}"
            )

        cache[docname] = {"fingerprint": fingerprint, "summary": summary}
        try:
            self._save_summary_cache()
        except OSError as error:
            logger.warning(
                "Could not persist the llms.txt page summary cache; "
                "summaries will be regenerated on the next build: %s",
                error,
            )
        return summary

    @staticmethod
    def extract_description_from_markdown(md_file: Path) -> str:
        """Extract a content-based description from a markdown file.

        Returns the first 100 characters of the first meaningful paragraph,
        or a filename-based fallback if no suitable paragraph is found.
        """
        try:
            with open(md_file, encoding="utf-8") as f:
                content = extract_prose(f.read(), ignore_code_blocks=True)
                lines = content.split("\n")
                plain_text_lines = markdown_lines_to_plain_text(lines)
                anchor = re.compile(r"^<a\b[^>]*>\s*</a>$", re.IGNORECASE)

                # Skip HTML comments and look for the first meaningful paragraph
                for line, plain_text in zip(lines, plain_text_lines):
                    line = line.strip()
                    # Skip empty lines, headings, anchors, and HTML comments
                    if (
                        line
                        and not line.startswith("#")
                        and not line.startswith("<!--")
                        and not line.startswith("-->")
                        and not line.startswith("..")
                        and not line.lower().startswith("<meta ")
                        and not anchor.match(line)
                    ):  # Ensure it's substantial content
                        if len(plain_text) > 10:
                            return (
                                plain_text[:100] + "..."
                                if len(plain_text) > 100
                                else plain_text
                            )

                # Fallback descriptions based on filename
                base_name = md_file.stem.replace(".html", "")
                if base_name == "index":
                    return "Main documentation page"
                elif base_name == "test":
                    return "Testing and example page"
                else:
                    return "Page content"
        except Exception:
            # Fallback descriptions based on filename
            base_name = md_file.stem.replace(".html", "")
            if base_name == "index":
                return "Main documentation page"
            elif base_name == "test":
                return "Testing and example page"
            else:
                return "Page content"


def _env_config_values(config) -> dict[str, Any]:
    """Return the current values of config options that invalidate doctrees."""
    return {item.name: item.value for item in config.filter("env")}


def _encode_primary_config_value(value: Any) -> Any:
    """Encode a Sphinx config value into a JSON-serializable structure."""
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise TypeError(f"Non-finite float is not JSON-serializable: {value!r}")
        return value
    if isinstance(value, Path):
        return {PRIMARY_CONFIG_TYPE_KEY: "path", "value": str(value)}
    if type(value) is list:
        return [_encode_primary_config_value(item) for item in value]
    if type(value) is tuple:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "tuple",
            "value": [_encode_primary_config_value(item) for item in value],
        }
    if type(value) is set:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "set",
            "value": [_encode_primary_config_value(item) for item in value],
        }
    if type(value) is frozenset:
        return {
            PRIMARY_CONFIG_TYPE_KEY: "frozenset",
            "value": [_encode_primary_config_value(item) for item in value],
        }
    if type(value) is dict:
        if all(type(k) is str for k in value) and PRIMARY_CONFIG_TYPE_KEY not in value:
            return {k: _encode_primary_config_value(v) for k, v in value.items()}
        return {
            PRIMARY_CONFIG_TYPE_KEY: "dict",
            "items": [
                [_encode_primary_config_value(k), _encode_primary_config_value(v)]
                for k, v in value.items()
            ],
        }
    raise TypeError(f"Unsupported primary config value type: {type(value).__name__}")


def _decode_primary_config_value(value: Any) -> Any:
    """Decode a JSON value produced by ``_encode_primary_config_value``."""
    if isinstance(value, list):
        return [_decode_primary_config_value(item) for item in value]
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
                return tuple(_decode_primary_config_value(v) for v in value["value"])
            if kind == "set":
                if not isinstance(value.get("value"), list):
                    raise ValueError("Invalid encoded set value")
                return {_decode_primary_config_value(v) for v in value["value"]}
            if kind == "frozenset":
                if not isinstance(value.get("value"), list):
                    raise ValueError("Invalid encoded frozenset value")
                return frozenset(
                    _decode_primary_config_value(v) for v in value["value"]
                )
            if kind == "dict":
                items = value.get("items")
                if not isinstance(items, list):
                    raise ValueError("Invalid encoded dict value")
                decoded = {}
                for entry in items:
                    if not isinstance(entry, list) or len(entry) != 2:
                        raise ValueError("Invalid encoded dict item")
                    k, v = entry
                    decoded[_decode_primary_config_value(k)] = (
                        _decode_primary_config_value(v)
                    )
                return decoded
            raise ValueError(f"Unknown encoded primary config type: {kind!r}")
        return {k: _decode_primary_config_value(v) for k, v in value.items()}
    return value


def _dump_primary_config(values: Mapping[str, Any]) -> str:
    """Serialize changed primary config values as JSON."""
    encoded = {
        name: _encode_primary_config_value(value) for name, value in values.items()
    }
    return json.dumps(encoded, allow_nan=False)


def _load_primary_config(raw: str) -> dict[str, Any]:
    """Deserialize changed primary config values from JSON."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Primary config payload must be a JSON object")
    return {
        name: _decode_primary_config_value(value) for name, value in payload.items()
    }


def _apply_primary_config(app: Sphinx, config) -> None:
    """Restore env-rebuild values the primary build set after loading conf.py.

    Sphinx compares these against the pickled environment before any
    ``builder-inited`` handler runs, so they must be applied at
    ``config-inited`` for the Markdown sub-build to reuse the primary doctrees.
    """
    path = os.environ.get(PRIMARY_CONFIG_ENV)
    if not path:
        return
    try:
        values = _load_primary_config(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not load primary build config from %s: %s", path, exc)
        return
    for name, value in values.items():
        if name in config:
            setattr(config, name, value)


def setup(app: Sphinx) -> dict[str, Any]:
    """Set up the Sphinx extension."""
    app.setup_extension("sphinx_llm.summary")
    if app.tags.has("sphinx_llm_markdown"):
        app.setup_extension("sphinx_markdown_builder")
        app.add_builder(SphinxLlmMarkdownBuilder)
        app.connect(
            "config-inited",
            _apply_primary_config,
            priority=CONFIG_SNAPSHOT_PRIORITY,
        )
    app.add_config_value("llms_txt_enabled", True, "")
    app.add_config_value("llms_txt_description", "", "env")
    app.add_config_value("llms_txt_details", "", "env")
    app.add_config_value("llms_txt_build_parallel", True, "env")
    app.add_config_value("llms_txt_reuse_doctrees", True, "env")
    app.add_config_value("llms_txt_markdown_docinfo", False, "env")
    app.add_config_value("llms_txt_suffix_mode", "auto", "env")
    app.add_config_value("llms_txt_full_build", False, "env")
    app.add_config_value("llms_txt_nested_enabled", True, "env")
    app.add_config_value("llms_txt_exclude", [], "env")
    app.add_config_value("llms_txt_override_source", "", "env")
    app.add_config_value(
        SUPPRESS_UNKNOWN_NODE_WARNINGS_CONFIG,
        False,
        "env",
        types=(bool, list, tuple),
    )
    app.add_config_value(PRESERVE_UNKNOWN_NODES_CONFIG, True, "env", types=(bool,))
    app.connect("config-inited", validate_suppress_unknown_node_warnings)
    app.connect("builder-inited", _add_audience_tags)
    if "markdown_http_base" not in app.config.values:
        app.add_config_value("markdown_http_base", "", "env")
    generator = MarkdownGenerator(app)
    generator.setup()

    return {
        "version": __version__,
        "parallel_read_safe": True,
        "parallel_write_safe": True,
    }
