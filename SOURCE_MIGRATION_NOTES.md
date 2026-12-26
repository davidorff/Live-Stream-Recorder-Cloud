# Source migration notes — Live Stream Recorder V366

## Repository separation

- Dedicated public repository: `davidorff/Live-Stream-Recorder-Cloud`
- Existing public source baseline: V363, commit `eeb48c13652e1b9286b4cb913dfef38ef88c0ef5`
- V366 cloud-sync branch: `work/lsr-v366-cloud-sync-20261226`
- V366 source input: `b270272a1f4b3a858fbe0fe3934eae50ee64c0e1`
- App version: V366
- Edge Bridge: V365 / manifest 0.53.0

The existing private `davidorff/RenameLite` repository, its branches, history, Actions configuration, and RenameLite application are left untouched. Only the LSR runtime files and regression tests needed to move the already-public LSR cloud repository from V363 to V366 are synchronized.

## Included

- V366 app and runtime policy module.
- V365 Bridge background and manifest update.
- V365 HLS browser-context and single-MP4 writer updates.
- V332–V366 tests needed by the V366 cloud validation workflow.
- V366 build information, changelog, patch notes, and pending test report.
- Separate manual-only V366 GitHub Actions workflow.

## Excluded

- RenameLite source and other unrelated applications.
- Original private-repository Git history and unrelated branches.
- `app_crash.log`, diagnostic logs, user-specific settings, cookies, credentials, browser profiles, caches, recording output, and temporary media.
- Legacy V100–V331 report accumulation and obsolete release/package files not required by the active V366 runtime.

## Validation and release scope

The V366 workflow runs on a standard GitHub-hosted `ubuntu-24.04` runner and is manual-only. It checks source-scope allowlisting, Bridge V365 identity and no-CDP policy, Python/JavaScript syntax, V366 evidence TTL and YouTube backoff, inherited HLS/Worker/MSE regressions, and the source overlay ZIP CRC/SHA-256.

The output is a V363-to-V366 source/update overlay and Draft Release, not a standalone Windows EXE. Cloud tests do not prove end-to-end recording behavior on the user's Edge/browser environment; that still requires real user-PC verification.
