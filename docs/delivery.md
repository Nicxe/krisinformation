# Validating a change

Open one pull request against `dev`. Wait for every applicable check, confirm the
tested head and base are still current and inspect the push run after merge.
Repeat those checks during a separately approved promotion.

## Checks and permissions

The existing required check **validate / validate** now evaluates all four
jobs. A failed, cancelled or skipped prerequisite fails that check. Keeping
its name preserves the existing ruleset context on `main`.

| Job | What it checks |
| --- | --- |
| integration | Official Hassfest and HACS integration validators, pinned by image digest |
| python_quality | Python dependency consistency, pinned Ruff and the Linux Home Assistant suite |
| check_card_syntax | Node tests, byte comparison against the locked build and offline Chromium |
| delivery | Release tool installation, both npm lockfile audits, workflow lint and branch sync tests |

The validation jobs have read access to repository contents. They do not inherit
secrets. The HACS step gets the read-only workflow token with comments disabled.
An npm advisory at high or critical severity, an unavailable audit service or a
failed dependency installation stops validation. Review lower severity findings
in the logs too. Python's `pip check` checks dependency compatibility only.

A push to `beta` or `main` can call the local release workflow after validation.
A pull request, a manual validation and a `dev` push cannot. The job checks
out the triggering SHA, checks the remote tip again, then runs the locked
semantic-release executable. A superseded revision stops before the draft.
Push runs do not cancel an in-progress release. The GitHub token is passed to
the release command for tags, drafts and issue/PR integration. There is no npm
publishing or private registry credential. Inspect the draft before publication.

Keep the actor, author and source repository checks for Dependabot. Its pinned
workflow can request automatic merging for eligible changes pending protection.
It cannot serve as branch protection. For untrusted or major updates require
manual review. Check actual repository rules before relying on enforcement.
Consider requiring the aggregate check and a pull request on development and
beta branches after reviewing how the sync bot will be allowed to fast-forward.
Changing rulesets and bypass rights requires a separate repository decision.

## Updating pins

Review monthly and when an upstream security fix is published. Resolve tags
to full commits in the original repository and review changes, including
actions called by shared workflows. For the official validators, compare
the wrappers in [home-assistant/actions](https://github.com/home-assistant/actions/tree/master/hassfest)
and [hacs/action](https://github.com/hacs/action) and update the underlying
GHCR digests. Verify actionlint archives against the upstream release digest.
Update lockfiles only in the relevant project. Keep the local npm publishing
guard in the root workspace.

Run actionlint, the local synchronization scenarios, both npm audits, the
locked card build check, browser suite, Ruff and the Linux HA suite. Check the
validator logs for an actual integration run against the expected repository.
Review updates to the test floor and supported Python/Node versions separately.
Pins cover the specified actions, workflows, archives and images. Hosted
runner images, OS packages and transitive Python dependencies can still change.

See GitHub's [secure use reference](https://docs.github.com/en/actions/reference/security/secure-use),
[workflow dependencies](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idneeds)
and [reusable workflow guide](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows).

## After manual publication

The publication workflows keep the existing release-type and target-branch
conditions. They can fast-forward `dev` from `beta` or `beta` from `main`
only at the published commit. An equal or newer target containing that
commit needs no update. A moved source, unexpected tag, missing branch or
divergent target stops the job. Inspect both histories and reconcile through a
reviewed pull request. Never reset a branch over independent changes.

Run `bash scripts/test_sync_release_branch.sh` to exercise these cases against
a temporary local Git remote. No publication or GitHub credentials are needed.
After publication, verify the target commit directly. Do not rely on a new
push workflow being started by a workflow token.
