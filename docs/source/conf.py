# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Configuration for the primary project documentation."""

project = "sphinx-llm"
author = "NVIDIA Corporation"
copyright = "2026, NVIDIA Corporation"

extensions = ["myst_parser", "sphinx_llm.txt"]
html_theme = "nvidia_sphinx_theme"
# TODO: Enable once the docs move to a docs.nvidia.com base URL.
html_theme_options = {"public_docs_features": False}

# Dogfood LLM-friendly output without requiring a provider or network access.
llms_txt_summary_enabled = False
# Developer documentation is for contributors, not for users of the extensions.
llms_txt_exclude = ["developers/**"]
llms_txt_description = "Sphinx extensions for LLM-friendly documentation and build-time content generation."
llms_txt_details = """The project provides two extensions:

- `sphinx_llm.txt` publishes Markdown alongside HTML.
- `sphinx_llm.docref` renders authored or generated page summaries."""

# Exercise isolated sequential Markdown builds on the primary site.
llms_txt_build_parallel = False
llms_txt_reuse_doctrees = False

html_static_path = ["_static"]
