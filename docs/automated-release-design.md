# chromiumQ automated releases

Status: approved by the operator on 2026-10-22; implementation in Plan 0006.

This is the consolidated design from Plan 0005's three interview rounds. It
describes the approved automation contract; Plan 0006 records delivery evidence.

## Outcome

Keep the approved chromiumQ build current with Linux x86_64 production
Stable, automatically qualify and publish routine updates, and deploy them to
this user's workstation and Agent Browser. The browser remains available by
the terminal command, desktop browser choice and Agent Browser's
`stealthcdp_chromium` selection. Windows is a separate later lane.

The controller uses a dedicated managed checkout on this workstation, separate
from interactive source work. It does not modify retained browser profiles,
force-restart active browsers, change the OS default browser, or manage other
users or machines.

## Routine update

1. Check the official Linux Stable identity weekly on **Sunday at 03:00 America/Chicago**,
   catching up once after workstation unavailability. Support a manual trigger.
   An unchanged upstream version, approved patch queue and build recipe produce no rebuild or
   duplicate publication.
2. Permit one pinned run at a time. Coalesce additional triggers into the newest
   pending target; finish the current pinned run before starting that target.
   Keep durable stage receipts so interruption does not imply starting again.
3. Check resource headroom, fetch the exact upstream revision, synchronize
   dependencies and both browser/V8 optimization profiles, replay the approved
   patch queue and review the resulting source delta. A conflict is a repair
   case, not a routine update.
4. Build normal Chromium with the accepted official release configuration and
   explicit non-testing Chromium branding and H264/AAC codec settings. Query
   resolved codec/branding GN values before compilation. Stage in a candidate root without changing
   the installed/current release.
5. Require exact tag/version and provenance, clean patch replay, matching build
   configuration/recipe identity and optimization profiles, actual H264/AAC/WebM
   decoding, distribution metadata qualification, focused regressions for every
   retained repair, active-CDP smoke with `navigator.webdriver=false`, package
   hash/provenance checks and an isolated Agent Browser acceptance check.
   For the currently retained Blink repair this includes its exact regression
   and the surrounding `LineBreakerTest.*` suite, not a permanently fixed test
   count.
6. Record the pin, exported queue, metadata and qualification evidence in a
   routine PR. Merge it automatically only after the required checks pass.
   Honor current repository protections and refuse force-push or unexplained
   source changes. Controller-driven merging does not require changing the
   repository's native auto-merge setting.
7. Publish the qualified source tag and Linux portable/Debian artifacts using
   the existing release naming and public repository. Verify uploaded asset
   identities and digests before advancing the release channel. Reconcile an
   uncertain result by reading remote state instead of blindly repeating it.
8. Deploy the immutable release and atomically activate it for new launches.
   Keep the PATH/desktop entry and both Agent Browser manifest and executable
   registry binding consistent. Verify a fresh installed Agent Browser launch
   against the accepted binary identity and webdriver behavior.

Runtime state, credentials and raw logs remain outside Git. Public summaries
contain source identities and curated qualification evidence, not raw private
runtime output.

## Workstation budget and retention

At each scheduled or manual trigger, automatic mode chooses the fastest profile
whose memory floor fits current available memory. Below 16 GiB the conservative
worker can still recover or resume qualified work. New preparation defers at
its admission check while memory is below the floor. The selected systemd
worker enforces that profile for the whole run.

| Control | Accepted limit |
| --- | --- |
| Parallel compilation and dependency sync | Two conservative, eight standard |
| CPU | Two conservative, eight standard. Low priority in both |
| Memory | 16 GiB conservative, 32 GiB standard. No swap in either |
| Run duration | 36 hours conservative, 12 hours standard |
| Free-disk reserve | 200 GiB |
| I/O | Low priority |
| Local good installed releases | Active, previous and one additional release |
| Completed build intermediates | Retire after committed installed acceptance; installed rollback copies remain |
| Superseded terminal output | Retire after a newer committed deployment; retain newest failure and unfinished runs |
| Packaged integrate/publish failure | Retire compiler output after package and staged executable hashes verify; preserve retry assets and evidence |
| Logs | Ninety days, plus retained latest-failure evidence |

Retention runs at cycle startup and immediately after a committed deployment,
after its baseline and run receipt are durable. Candidate artifacts, packages,
and automation-owned `out/Automation-<run>` trees are intermediates, distinct
from installed rollback releases. A terminal run is superseded only by a newer
committed, accepted deployment. Cleanup errors are recorded in `retention.json`
and do not change a successful deployment into a failure. Unreadable same-user
process identities defer removal; live executable, cwd, open-file and mapping
references, selected staging paths, symlink traversal and mounts protect output.
Operator-managed `../src/out` and `../artifacts` are never covered by this policy.

The provider-free `automation.py --config <config> cleanup` action takes the
same controller lock and retries retention without fetching, publishing,
deployment, requeue, or notifications. Packaged integration/publication failures
also attempt retention immediately; compilation and deployment failures retain
their recovery output. A retry at integration/publication does not require the
compiler output, but still requires the staged artifact and verified packages.

On hosts with non-dumpable same-user processes, an optional read-only privileged
probe can supply the missing process visibility. Provision explicitly as root
using `scripts/install-process-probe.py --user <operator>`. This installs an
isolated stdlib probe under `/usr/local/libexec`, a fixed UID/root configuration
under `/etc/chromiumQ`, and two argument-free sudo commands. The probe reads executable, cwd, open-file and mapping references;
returns only paths within the configured Chromium roots; and checks PID start
identity. The controller accepts only fresh same-boot results for its UID/root.
Missing privileges, malformed/stale results or unreadable processes still defer
cleanup. Kernel ptrace/dumpability and browser/service settings are unchanged.

Provision from a reviewed merge using
`sudo /usr/bin/python3 -I scripts/install-process-probe.py --user "$USER"`.
This also installs the current probe. To restore those exact approved bytes
without an interactive prompt, run
`sudo -n -- /usr/local/libexec/chromiumQ-replace-probe`. The root-owned
helper embeds the payload and replaces only the fixed probe atomically.
It accepts no path, arguments or input payload. Reprovision as root to
approve different bytes. Compare the installed SHA-256 with the reviewed
probe before recovery. Retain the approval if the checkout changes.
To revoke replacement access, remove the replacement rule with visudo.

Defer a build when headroom is insufficient. Resource exhaustion fails the
candidate without changing the installed browser. Retention deletes only
unused automation-owned files; protect versions used by live browsers,
rollback versions and the latest failure evidence. Never delete public history
or operator-owned source/output directories. If protected data prevents the
disk reserve, stop and report the condition.

## Continuity and recovery

Activation changes subsequent launches. Existing browser sessions finish
normally, including during urgent security updates; prominently report older
running browsers rather than forcing their restart.

A failed installed-launch check automatically restores the previous known-good
activation, retains failure evidence and stops further deployments. It does not
restore profiles, terminate active peers or erase release history.

Quarantine a public release and withdraw it from the latest channel only when
a release defect is established. Retain its tag and assets. A workstation-only
failure causes local recovery; an uncertain failure stops further rollout for
investigation rather than declaring the public artifact defective.

Allow one retry for a verified transient fetch/download failure. Do not repeat
identical failed builds or tests. Resume uncertain publication or deployment
only after reading back the actual outcome and matching its operation identity.

## Repair drafting

A non-routine failure stops release advancement and opens or updates a
deduplicated failure/repair issue. For each failed target, permit one Codex
draft attempt in a separate repair workspace, capped at **30 minutes** by the
controller's outer process/service limit. Use installed Codex and its configured
model/access; do not introduce another paid provider or silently change models.

A successful draft becomes a repair PR requiring human review. The repair
worker has no delegated release, merge or deployment authority. If Codex access
or safe owned-job containment cannot be qualified, retain a report instead of
launching an uncontrolled job. Preserve failure evidence. The same failed
target requires explicit requeue or changed input before another attempt.
The limit is wall time, not a claimed token or dollar cap.

## GitHub and reporting

Use the installed **`gh` CLI with its existing login** for repository-scoped
controller operations. No new GitHub App or credential setup is required.
Never copy authentication material into source, artifacts, logs or model
prompts. Authentication failure stops remote advancement.

Create/update one deduplicated GitHub issue for actionable failures or repair
proposals. Record successes in release notes and durable run receipts. If an
authentication/network failure also prevents issue creation, retain the
undelivered notification and local error receipt; do not claim it was delivered.

## Implementation acceptance

Implement and test stage transitions, idempotence, interruption/readback,
resource gating, active-version retention, rollback and repair timeout handling
with isolated fixtures before arming the schedule. Qualify the real installed
`gh`, Agent Browser and bounded Codex paths rather than equating installed tools
with working unattended execution.

Adopt the already qualified Stable 156 release as the starting baseline and
verify the unchanged-version path without republishing or needlessly rebuilding
it. Exercise the installation/selection checks with disposable browser work and
verify owned-process cleanup. A future new Stable release still requires the
complete build and qualification path before publication or activation.

Final design confirmation precedes implementation. After that confirmation,
ordinary implementation, testing and activation of this agreed automation do
not require repeated approval; only a material departure from this scope does.

## Decision sources

Plan 0005 records the exact questionnaire revisions and responses. ADRs 0001–0005
record placement, continuity, recovery, integration and credential trade-offs.
