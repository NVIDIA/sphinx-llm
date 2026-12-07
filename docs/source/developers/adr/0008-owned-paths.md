# ADR 0008: sphinx-llm only overwrites the paths it owns

sphinx-llm overwrites only **Owned paths**: those selected by the current
configuration. It never deletes files that it did not write in the current build
and never guesses which files are stale. If two documents would be published to
the same path, the build fails before anything is written.

## Considered Options

- **An ownership manifest with stale-file cleanup.** We don't do this because it
  is outside the llms.txt specification and risks deleting user-authored `.md`
  files. Files left over after changing modes are acceptable.
