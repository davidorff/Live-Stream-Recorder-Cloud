# Live Stream Recorder Cloud

Live Stream Recorder **V363** source repository and GitHub-hosted validation workflow.

## Source baseline
- Source version: V363
- Edge Bridge: V363 / manifest 0.52.98
- Original private source branch: `work/lsr-v363-parent-response-source-probe-20261225`
- Source HEAD: `dc0ac6d51124f3e346162567481456c3fbf50572`
- Only the current LSR application, Edge extension, HLS engine, current helper modules, bundled urllib3 files, V332+ observer/regression tests, and V363 source reports are included.
- No RenameLite files, unrelated repositories, private-repository history, legacy release archives, prior version report collection, or crash logs are included.

## Cloud validation
1. Open **Actions**.
2. Select **LSR V363 parent-frame response source probe**.
3. Choose **Run workflow** on `main`.

The workflow uses a standard GitHub-hosted `ubuntu-24.04` runner to run the V363 source contracts, JavaScript/Python syntax checks, inherited regression tests, and source ZIP allowlist/CRC/SHA-256 validation. It publishes the source-only candidate to a **Draft Release**.

The generated ZIP is a source/update package, not a standalone Windows executable. V363's one-byte network feasibility probe does not establish full independent episode download or completed MP4 recording. Real browser/network and full recording behavior still require user-PC testing.

## Storage policy
- No local or self-hosted build is used.
- The workflow does not upload intermediate Actions artifacts.
- Test artifact retention is 1 day by default and never more than 3 days.
- The scheduled janitor only deletes Actions artifacts older than 3 days; it never deletes Releases or Release assets.

See [SOURCE_MIGRATION_NOTES.md](SOURCE_MIGRATION_NOTES.md) and [CI_ARTIFACT_RETENTION_POLICY.md](CI_ARTIFACT_RETENTION_POLICY.md).
