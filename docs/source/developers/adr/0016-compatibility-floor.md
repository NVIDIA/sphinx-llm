# The library supports Python 3.9 and Sphinx 5.1 and tests the whole range

sphinx-llm supports the oldest Python and Sphinx versions that its dependencies
support, currently Python 3.9 and Sphinx 5.1, so the floor is not self-imposed.
CI tests every supported Sphinx major release and Python version, plus a job
that resolves direct dependencies to their lowest allowed versions.

## Consequences

The code carries compatibility shims for older Sphinx and docutils, and some
dependency floors are lower than they might otherwise be; for example
`markdown-it-py>=2.2` is required for MyST on Sphinx 5.
