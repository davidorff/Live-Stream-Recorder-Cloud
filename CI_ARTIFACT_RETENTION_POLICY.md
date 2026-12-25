# CI Artifact Retention Policy

- Standard GitHub-hosted runners only; no self-hosted or paid larger runners.
- No local-PC builds.
- Test-only Actions artifacts default to 1 day; explicit exceptions may use 2–3 days, never more than 3.
- Final candidate packages are uploaded to Draft Releases for manual review.
- Do not upload intermediate source trees, toolchains, dependency caches, temporary files, or raw debug logs.
- The scheduled janitor may delete only Actions artifacts older than 3 days. It must not delete Releases, Release assets, branches, tags, caches, source files, or user data.
- If free Actions allowance or a platform limit blocks the build, stop; do not switch to paid usage.
