# ADR 0018: Releases are published only from annotated version tags on main

The **Project version** comes from git tags through `hatch-vcs`. A release is
cut by pushing an annotated `vMAJOR.MINOR.PATCH` tag on a chosen commit of
`main`; there are no release branches and no pre-releases. A validation job
checks the tag format, that the tag is annotated, and that the commit is on
`main` before the GitHub release and the PyPI upload (trusted publishing) run.
Because the tag is the version and PyPI versions can never be reused, a stray,
mistyped or unmerged tag must never publish.

## Considered Options

- **Publishing from any pushed tag.** We don't do this because a single mistaken
  tag would ship a release.
- **Release branches.** We don't use them; fixes land on `main` and ship in the
  next release.
- **Pre-releases.** We don't publish them; only final `vMAJOR.MINOR.PATCH` tags
  are released.
