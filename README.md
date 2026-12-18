# release-workflows

Reusable GitHub Actions workflows that Black Lantern Security repositories call to test, build, check and
publish releases. Callers execute this code with their own permissions and secrets, so it is held to the
same release controls as the projects it publishes.

| Workflow | Purpose |
|---|---|
| `python-tests.yml`, `python-versions.yml`, `rust-tests.yml` | Test matrices |
| `codecov.yml` | Uploads the coverage `python-tests.yml` saves to Codecov by OIDC, no stored token, from its own job |
| `dev-security.yml` | Dependency review and workflow lint (`actionlint`, `zizmor`), the security checks `dev` requires |
| `stable-guard.yml` | Checks a pull request into `stable` is release-ready: a MAJOR.MINOR.PATCH version, matching chart versions, no git dependencies |
| `release-check.yml` | Runs on `stable` only: reads the version, refuses a partly published release, checks merged-PR provenance and that the `release` environment is protected. The version comes from the package manifest (`pyproject.toml`, `Cargo.toml`), or from a `VERSION` file at the repository root in a repository without one, such as a Go or Docker-only repository; where both exist they must agree |
| `maturin-wheels.yml`, `crates.yml`, `docker.yml` | Build and publish artifacts |
| `docker-dev.yml` | `dev` channel images on GHCR (not releases) |
| `publish.yml` | Creates the tag and GitHub release with the release App, after everything is published |
| `cla-reusable.yml` | CLA check. The agreement and signatures live in [`CLA`](https://github.com/blacklanternsecurity/CLA), signatures on its bot-only `signatures` branch. On a pull request opened by a member or named bot, other members and named bots are exempt; on one opened by anyone else, the opener and every commit author must sign, members included. Reads every commit (over 250, through the compare API); over 100 commits, where the upstream action sees only the first 100, it checks each author who must sign against the signature file itself and fails naming any who haven't signed. Fails, for a maintainer to handle, a pull request whose commits can't all be read, one with a commit whose author has no GitHub login, or one whose outside opener has no commit in it |

## Using a workflow

Pin a release by full commit SHA, with the version as a comment:

```yaml
jobs:
  check:
    uses: blacklanternsecurity/release-workflows/.github/workflows/release-check.yml@<full sha of the tag> # v1.0.0
    secrets:
      BLS_RELEASE_PRIVATE_KEY: ${{ secrets.BLS_RELEASE_PRIVATE_KEY }}
```

Use the SHA of a `v*` tag of this repository, never a branch. Tags here are created only by the release
App and can't be moved or deleted, so a version comment always matches its SHA.

`release-check.yml` and `publish.yml` read the release App key, and `docker.yml` reads `DOCKER_USERNAME` and
`DOCKER_TOKEN`, in jobs that run in the caller's `release` environment. A reusable workflow gets an
environment secret only when the caller passes it, so map each by name as above, alongside any other secrets
such as `registry-token`. The caller's own job can't read the
value; GitHub supplies it inside the environment.

Call `dev-security.yml` from a workflow that runs on `pull_request`, with a job named `dev-security`, so the
checks a `dev` ruleset requires are `dev-security / dependency-review` and `dev-security / workflow-lint`:

```yaml
on:
  pull_request:

permissions:
  contents: read

jobs:
  dev-security:
    uses: blacklanternsecurity/release-workflows/.github/workflows/dev-security.yml@<full sha of the tag> # v1.1.0
```

For coverage, pass `coverage: true` to `python-tests.yml`, which saves each leg's `cov.xml` as an artifact, and
call `codecov.yml` as a second job. Only that job holds `id-token: write`: it uploads by OIDC with no stored
token, runs no project code, and skips fork pull requests. `!cancelled()` keeps the passing legs' coverage when
one leg fails.

Put these two jobs in a workflow that no other workflow calls, such as `coverage.yml` below. GitHub checks
permissions down the whole call chain when a run starts: if `publish.yml` (or any other workflow) called the
workflow holding the `codecov` job, its calling job would have to grant `id-token: write` too, and without it
every run of that caller fails to start. Keep the tests job your `publish.yml` calls free of the `codecov` job:

```yaml
# .github/workflows/coverage.yml: called by nothing else
on:
  pull_request:
  push:
    branches: [dev]

permissions:
  contents: read

jobs:
  python:
    uses: blacklanternsecurity/release-workflows/.github/workflows/python-tests.yml@<full sha of the tag> # v2.0.0
    with:
      coverage: true

  codecov:
    needs: python
    if: ${{ !cancelled() }}
    permissions:
      contents: read
      id-token: write
    uses: blacklanternsecurity/release-workflows/.github/workflows/codecov.yml@<full sha of the tag> # v2.0.0
```

`release-check.yml` refuses a release if any commit on `stable` since the latest `v*` tag didn't arrive through a
pull request merged into `stable`. A repository joining the flow whose history since its last hand-made release
holds direct pushes can pass `provenance-baseline: <full sha>`: a reviewed commit on `stable`'s first-parent line
(usually the tip of `stable` when the cut-over PR is opened). Provenance is then checked from that commit; every
commit it exempts is printed as a warning for the approving lead, and once a release tag is newer than it, the
input has no effect. It is a cut-over exception recorded in the publishing policy: remove it after the first
release.

## How changes land

- `dev`: pull request, required tests and security checks (CodeQL, dependency review, `actionlint`,
  `zizmor`). No approval needed.
- `stable`: pull request from `dev`, approved by a code owner other than the last pusher, required checks.
  Nobody bypasses it.
- A merge to `stable` runs `release.yml`, which tags the merge commit `v<version>` from `pyproject.toml`.
  It stops twice at the `release` environment, once before checking the release credentials and once
  before publishing, and each stop needs a `development-leads` approval.

Versions follow semantic versioning: a change to a workflow's inputs, outputs, secrets or required
permissions that a caller must act on is a major version.

## Tests

```bash
uv run --group dev pytest
uv run --group dev actionlint
```
