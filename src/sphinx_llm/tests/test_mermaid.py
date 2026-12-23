# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Integration coverage for Mermaid diagrams in Markdown sidecars."""

import subprocess
import sys

import pytest


def test_html_build_preserves_mermaid_source_in_markdown(tmp_path):
    pytest.importorskip("sphinxcontrib.mermaid")
    source = tmp_path / "source"
    source.mkdir()
    output = tmp_path / "output"
    (source / "conf.py").write_text(
        'extensions = ["sphinx_llm.txt", "sphinxcontrib.mermaid"]\n'
        'project = "Mermaid test"\n'
        "llms_txt_build_parallel = False\n"
        'mermaid_output_format = "raw"\n',
        encoding="utf-8",
    )
    (source / "index.rst").write_text(
        """Diagrams
========

.. mermaid::

   graph TD
       A --> B

.. mermaid::

   ---
   title: Deployment
   config:
     theme: forest
   ---
   flowchart LR
       Build --> Deploy
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "sphinx", "-W", "-b", "html", str(source), str(output)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "unknown node type: <mermaid:" not in result.stderr
    markdown = (output / "index.html.md").read_text(encoding="utf-8")
    assert "```mermaid\ngraph TD\n    A --> B\n```" in markdown
    assert (
        "```mermaid\n---\ntitle: Deployment\nconfig:\n  theme: forest\n---\n"
        "flowchart LR\n    Build --> Deploy\n```"
    ) in markdown
    html = (output / "index.html").read_text(encoding="utf-8")
    assert html.count('class="mermaid"') == 2
