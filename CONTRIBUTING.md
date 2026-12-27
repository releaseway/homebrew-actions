# Develop homebrew-actions

Use Python 3, Bash, Git and Ruby. The [CI workflow](.github/workflows/test.yml)
defines the Ruby toolchain and runner matrix. Consumer repositories call the
[public workflows](README.md) without cloning this repository.

## Validate a change

Run deterministic regressions from the repository root:

```sh
python3 test/formula-generator.py
python3 test/workflow-contracts.py
python3 test/publish-scripts.py
python3 test/formula-validation.py
python3 test/setup-deploy-key.py
python3 test/tap-maintenance.py
python3 test/release-evidence.py
python3 test/evidence-bundle.py
python3 test/release-set-evidence.py
python3 test/homebrew-feature-evidence.py
python3 test/platform-contracts.py
python3 test/validation-evidence.py
python3 test/release-inputs.py
python3 test/release-reuse.py
python3 test/ci-contract.py
python3 test/release-preparation.py
python3 test/verify-shared.py
python3 scripts/verify-shared.py --remote
git diff --check
```

`platform-contracts.py` checks generated models without Homebrew by default.
Set `RELEASEWAY_BREW_CONTRACTS=1` on a host with Homebrew to exercise its actual
Formula loader. A passing model check does not establish native installation.
CI runs the regression suite on Linux and macOS, enables loader coverage on macOS,
checks shell/Ruby syntax and lints the reusable workflows.

## Preserve implementation ownership

The Formula action validates inputs in its shell entrypoint and loads
`internal/formula/render.rb` from the pinned automation checkout. Workflow pins
also pin that renderer and the internal scripts. Preserve generated Formula bytes
and public workflow outputs when changing their implementation.

## Change shared release files

The files listed in [`scripts/shared.lock.json`](scripts/shared.lock.json) are
copies of release scripts, tests and workflows from `releaseway/actions`. Do not
edit them here. Change them in `releaseway/actions`, push it to `main`, run its
`scripts/sync-shared.py --to <this checkout>`, then commit and push the result
here.

The CI `docs` job runs `scripts/verify-shared.py --remote`. It fails when a copy
differs from the lock, when copies are behind `releaseway/actions` `main`, or
when the lock records a commit that is not on that `main` yet. A shared change
in `releaseway/actions` therefore blocks this repository's CI and tag releases
until it is synced here. When `releaseway/actions` cannot be fetched, the
`--remote` comparison fails and reports that it could not check. Dependabot skips the two shared workflows; their
action updates arrive through the sync.

## Approve an automation release

Full automation releases require the newest successful branch CI at the tag's SHA and
matching public Homebrew `acceptance-runs`. Both the legacy public and
revision/platform campaigns are required; the gate preserves a durable approval
asset. See
[archive verification](https://github.com/releaseway/actions/blob/main/docs/release-evidence.md)
and the [candidate guide](https://github.com/releaseway/release-fixture#candidate-release-readiness)
for literal candidate pins, fixture taps, retention and retries. Local tests do not
replace those public native acceptance runs.

Documentation-only releases can reuse an authenticated full approval when all
other Git inputs match. They still check current documentation, source identity
and the new Release asset. Tags perform a lightweight branch-CI identity check.
The archive guide explains the initial full approval, revocation and forced full
checks. Source, Formula and native validation policies remain unchanged.

To let the release workflow create the tag, dispatch it with the new `tag` and the
candidate's full `commit` SHA on `main`. It checks the CI and acceptance evidence first
and creates the tag only when they pass. The tag never moves: a retry accepts the same
binding and rejects another commit. Omit `commit` to publish a tag you pushed yourself.

Finish a release before you merge workflow changes to `main`. GitHub refuses to create
the tag or the release when the candidate's `.github/workflows` differ from `main`,
including for a tag you pushed yourself.

Read the publication summary to distinguish the reused approval from this candidate:
`original SHA` and `original verification` identify the full campaign, while
`current CI` identifies this candidate's checks. `verification` reports whether the
release used a fresh full approval or an equivalent approval.
