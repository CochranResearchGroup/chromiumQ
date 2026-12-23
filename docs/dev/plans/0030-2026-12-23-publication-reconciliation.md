# 0030 | Reconcile GitHub publication after integration

Owner — controller maintainer. Status — local repair for issue #41.

Reproduce the blank error and empty draft with a delayed list response.
Bound visibility reads, pin subsequent reads to the release ID and fail
closed on digest or identity conflict. Never retry a write on a stale read.

Match the active failed publication to the integrated queue and recipe
before explicit recovery. Preserve its original run ID and failed receipt.
No automatic retry, rebuild, live publication or activation during validation.

Use provider-free publisher and controller tests and the full local suite.
After review and merge, install the merged controller, verify its generation
and reconcile the exact draft and package hashes before explicit recovery.
Confirm installed acceptance and retention separately.

## Validation on the 1e67488 base

- A single stale list after creation raised StopIteration twice before the fix.
  The immediate-visibility control passed. The original API payload is unavailable.
- python3 -m unittest discover -s tests passed 136 tests. Two additional
  guard cases passed in the final 12-test focused run using
  PYTHONPATH=tests python3 -m unittest test_release_visibility test_automation.ControllerTests.test_requeue_after_export_uses_original_publication
- Replaying the failed receipt against its seven local files with simulated
  GitHub and deployment calls selected the original run, issued no build,
  and reached the deployment fixture once. Live recovery remains pending.
- not_spawned — the same publisher fixture was needed throughout diagnosis
  and verification. The primary compared both control outcomes directly.
