# Live Stream Recorder Cloud

**Current source:** V366  
**Edge Bridge:** V365 / manifest 0.53.0

This is the dedicated public cloud repository for the Live Stream Recorder application. The original mixed private repository remains unchanged; RenameLite application source and its commit history are not included here.

## Cloud validation and package

1. Open **Actions**.
2. Select **LSR V366 evidence TTL and YouTube retry backoff**.
3. Choose **Run workflow** on the V366 cloud-sync branch or `main` after merge.

The workflow uses a standard GitHub-hosted `ubuntu-24.04` runner. It validates Python and JavaScript syntax, the V366 evidence-expiry and YouTube backoff policy, the V365 MP4 overlap behavior, inherited V263/V348 and V332–V365 regression contracts, and ZIP CRC/SHA-256 integrity.

A successful run publishes a **Draft Release** containing the V363-to-V366 source/update overlay. This Ubuntu workflow remains a source-validation/package job and does not build a Windows EXE. The package includes the updated application, Bridge V365 manifest/scripts, HLS browser context, MP4 writer, V366 runtime policy, and relevant test/build notes.

## Preserved operational constraints

- Existing GitHub Actions workflows in the original private repository are not deleted or modified.
- No paid runner, local Windows build, or self-hosted runner is used.
- No CDP debugger permission is introduced.
- No unsafe fragment skipping, 403-to-404 conversion, FFmpeg remux/re-encode, or automatic deletion of user recordings is introduced.
- Secrets, user profiles, crash logs, local configuration, cache contents, and the original private repository history are excluded from this repository.
- A green CI run validates source contracts and package integrity; it does not replace real Edge/browser recording tests on the user's PC.

See [SOURCE_MIGRATION_NOTES.md](SOURCE_MIGRATION_NOTES.md).

## Windows x64 EXE build

The separate **LSR V366 Windows x64 EXE build** workflow runs on a standard GitHub-hosted `windows-2025` runner. It builds a windowless, single-file `LiveStreamRecorder.exe` with CPython 3.12 x64 and the Python/Tk runtime bundled, then smoke-tests the frozen resources and publishes a separate Draft Release (`lsr-v366-windows-exe-20261226`). It does not replace or modify the V366 Ubuntu validation workflow or its existing source-overlay Release.

The EXE package is an overlay for an existing V366 installation, not a clean-install installer. Keep the existing `tools\\ffmpeg.exe`, yt-dlp/Deno binaries, Edge extension identity, Native Messaging registration, AppData, settings, evidence, recordings and recovery files. Media tools are intentionally external and are neither bundled nor overwritten. `run_hidden.vbs` prefers the packaged EXE when present and falls back to the existing CPython `app.py` path when the EXE is absent.

The Windows build runs only on GitHub-hosted infrastructure; it does not use a self-hosted runner, local PC build, Actions cache, or long-retention Actions Artifact. CI verifies executable architecture, bundled resource paths, bridge identity and packaging integrity. Real Edge/browser recording on the user's PC remains a separate required check.
