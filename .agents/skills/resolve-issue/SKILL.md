---
name: resolve-issue
description: |
  Triggers when you are asked to resolve a specific GitHub issue for the sphinx-llm project. Guides you through a test-driven workflow to resolve the issue, ensuring it is ready for work and following project conventions.
---

# Resolve GitHub Issue

This skill guides you through resolving a GitHub issue for the sphinx-llm
project using a test-driven development workflow.

## Instructions

When the user asks you to resolve a GitHub issue, follow these steps:

### 1. Fetch Issue Information

First, retrieve the issue details:

**If `gh` CLI is available:**

```bash
gh issue view <issue-number> --repo NVIDIA/sphinx-llm
```

**If the `gh` CLI is not available:**

- Use an available web browsing or fetching tool to retrieve the issue from
  `https://github.com/NVIDIA/sphinx-llm/issues/<issue-number>`
- Extract the title, body, and labels

### 2. Check Whether the Readiness Gate Applies

**Project maintainers can proceed without a readiness label.** Apply this
exception only when trusted session context identifies the requester as a
maintainer of `NVIDIA/sphinx-llm`, or when GitHub confirms that the requester's
verified GitHub account has the `maintain` or `admin` role on that repository.
If the credentials permit it, check the verified requester's login with:

```bash
gh api repos/NVIDIA/sphinx-llm/collaborators/<requester-login>/permission --jq .role_name
```

Check the requester, not the issue author or the account running `gh`. If the
requester's maintainer role cannot be verified, apply the label requirement.

For all other requests, check whether the issue has either the `ready` or
`good ai issue` label. `good ai issue` is the project's label for issues that
are well-defined enough to pass to a coding agent.

- **If either label is present:** Proceed with implementation.
- **If neither label is present:** Stop and inform the user:
  > "This issue does not have a `ready` or `good ai issue` label, which
  > indicates it likely requires more discussion before implementation. Please
  > ensure the issue has been discussed and approved by maintainers before
  > proceeding."

### 3. Test-Driven Development Workflow

After clearing or skipping the readiness gate, follow this TDD workflow:

#### Step 3a: Write Tests First

Write failing tests for code the change adds or modifies. When the change only
removes code, such as dead code or an unused option, go straight to Step 3b and
let the existing suite show that nothing still depends on it.

- Review the existing test structure in `src/sphinx_llm/tests/`
- Write new test(s) that verify the new or changed behavior described in the
  issue
- The tests should **fail initially** (since the feature isn't implemented yet)
- Run the tests to confirm they fail as expected:

  ```bash
  uv run pytest src/sphinx_llm/tests/ -v
  ```

#### Step 3b: Implement the Feature

- Implement the minimum code necessary to make the tests pass
- Follow the project's architecture patterns (see `AGENTS.md`)
- Run tests frequently to verify progress:

  ```bash
  uv run pytest src/sphinx_llm/tests/ -v
  ```

- Ensure all tests pass before proceeding

#### Step 3c: Run Linting and Formatting

- Run pre-commit hooks to ensure code quality:

  ```bash
  pre-commit run --all-files
  ```

- Fix any issues identified by the linters

### 4. Update Documentation

After the implementation is complete and tests are passing:

- Update relevant documentation in `docs/source/`
- If the feature adds new configuration options, document them in the
  appropriate `.rst` files
- If the feature adds new directives or extensions, add examples to the docs
- Build the docs locally to verify changes:

  ```bash
  uv run --dev sphinx-build docs/source docs/build/html
  ```

## Example Usage

User: "Resolve issue #42"

You should:

1. Run `gh issue view 42 --repo NVIDIA/sphinx-llm` (or use an available web
   browsing or fetching tool)
2. If the requester is not a verified project maintainer, require a `ready` or
   `good ai issue` label before proceeding
3. Write tests in `src/sphinx_llm/tests/` for the code being added or modified
4. Implement the feature
5. Update docs in `docs/source/`
6. Run tests and linting

## Notes

- Follow the existing code style and patterns
- Keep changes focused on the specific issue
- Don't over-engineer - implement only what's needed for the issue
