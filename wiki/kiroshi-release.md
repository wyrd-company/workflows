# kiroshi-release

The release-watch handler for watch `kiroshi-t3code-stable` in `release-watches.yml`. A new stable `@wyrd-company/t3code-lib` release (`t3code-lib@X.Y.Z`) on `wyrd-company/t3code-client` starts it via webhook or feed poll, sequencing Kiroshi after `t3code-client` finishes updating and publishing.

1. It rejects explicit prereleases (`PRERELEASE=true`), non-`t3code-lib@X.Y.Z` tags, unpublished/draft/prerelease GitHub Releases (guarding tag-only replays), and non-stable `devDependencies.t3` targets, then reads the T3 Code version targeted by that `t3code-lib` release from `packages/t3code-lib/package.json` on the release tag.
2. It reads Kiroshi's latest stable pinned T3 Code version from `/workspace/t3code/kiroshi/main/release-inputs/*.json` (ignoring prerelease inputs and comparing semantically with `release-watch newer`) and Kiroshi's pinned `@wyrd-company/t3code-lib` version from `/workspace/t3code/kiroshi/main/packages/service/package.json`, stopping unless **both** the target T3 Code version and the `t3code-lib` version are newer than Kiroshi's pins. Standalone `t3code-lib` releases that do not advance the target T3 Code version are skipped so Renovate handles them.
3. Before planning or notifying, it confirms via `artifact-wait` (`NPM_WAIT_SEC` defaults to `0`) that `@wyrd-company/t3code-lib@<version>` is published on npm.
4. Otherwise it starts a thread in the Kiroshi project (`/workspace/t3code/kiroshi`) on Gemini Neon (`antigravity` / `gemini-4-neon`, `thought_level=high`), titled with both the target T3 Code version and the `t3code-lib` version. The thread plans the `@wyrd-company/t3code-lib` bump, release-input refresh, derivation and upstream compatibility checks, thin Desktop smoke check, and Intentional release as an epic, hands it off to a new top-level orchestrator thread via `t3_thread_launch`, settles itself via `t3_thread_organize`, and ends its reply with a structured `RESULT:` line (`handed_off` with `orchestrator_thread_id`, `skipped` with `reason`, or `failed`). It notifies ntfy with the thread's link when a new thread is created, waits via `t3-thread-wait` with `READ_RESULT: "true"` (`WAIT_SEC` defaults to 3600 seconds), and verifies that the planner confirmed a handoff or skip.
5. A failure of the handler itself, such as an unpublished tag replay, prerelease, wrong tag prefix, failed GitHub or npm check, missing or malformed pins, empty watch param, failed or stalled planning run, or a reply that does not confirm a handoff or skip, notifies ntfy.

The planning thread registers its git operator by copying the registration of the thread named in the watch's `OPERATOR_SOURCE` param (`git operator set --from`), which is registered to boblangley. Change the param to hand the watch to another operator's thread.

A retry or replay reuses an open (unsettled) planner thread by title without sending a duplicate start notification; if the earlier planner has already settled and the pins still qualify, a replay starts a new planner thread (and notifies), which resumes handoff if a planned epic has no orchestrator, forwards a newer `t3code-lib` version to an active orchestrator for the same T3 Code release, or skips if existing work already covers both versions. To start it again for a `t3code-lib` release:

```sh
release-watch replay kiroshi-t3code-stable t3code-lib@0.13.0
```

Test the handler with `tests/kiroshi-release/handler.sh`.
