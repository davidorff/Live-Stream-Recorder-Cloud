# Source migration notes — Live Stream Recorder V363

## Origin
- Private source repository: `davidorff/RenameLite`
- Source branch: `work/lsr-v363-parent-response-source-probe-20261225`
- Source HEAD: `dc0ac6d51124f3e346162567481456c3fbf50572`
- Target repository: `davidorff/Live-Stream-Recorder-Cloud`
- Only the Live Stream Recorder subtree was separated. The mixed RenameLite source and original commit history were not copied.

## Included
- Current V363 application and its Python support modules.
- Edge Bridge manifest and scripts.
- HLS engine sources, generated worker bundle, and engine regression tests.
- Current supporting tools and bundled urllib3 source/license material.
- V332–V363 observer/source-correlation contract tests and V363 build/changelog/test report files.
- Manual-only V363 GitHub-hosted validation workflow.

## Excluded
- RenameLite code and workflows.
- The original repository's commit history and unrelated branches.
- Old LSR V100–V331 version-report accumulation and older historical tool tests.
- Crash log, diagnostic logs, obsolete packaged releases, portable Python payloads, and unrelated project folders.

## Validation scope and limits
The migrated workflow retains V363's source policy tests, JavaScript/Python syntax checks, inherited regression tests, strict source ZIP allowlist, ZIP CRC test, SHA-256 calculation, and Draft Release verification.

V363 deliberately keeps CDP prohibited and browser MSE/decrypted Worker payload capture disabled. Its direct HTTP Range probe reads at most one byte. The source package is not a standalone Windows executable; complete independent recording and real user-PC recording behavior are not claimed as verified by CI.
