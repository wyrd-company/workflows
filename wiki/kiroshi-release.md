# kiroshi-release

The release-watch handler for watch `kiroshi-t3code-stable` in `release-watches.yml`. A new stable `@wyrd-company/t3code-lib` release (`t3code-lib@X.Y.Z`) on `wyrd-company/t3code-client` starts it via webhook or feed poll, sequencing Kiroshi after `t3code-client` finishes updating and publishing.

1. It rejects explicit prereleases (`PRERELEASE=true`), non-`t3code-lib@X.Y.Z` tags, and non-stable `devDependencies.t3` targets, then reads the T3 Code version targeted by that `t3code-lib` release from `packages/t3code-lib/package.json` on the release tag.
2. It reads Kiroshi's latest stable pinned T3 Code version from `/workspace/t3code/kiroshi/main/release-inputs/*.json` (ignoring prerelease inputs and comparing semantically with `release-watch newer`) and Kiroshi's pinned `@wyrd-company/t3code-lib` version from `/workspace/t3code/kiroshi/main/packages/service/package.json`, stopping unless **both** the target T3 Code version and the `t3code-lib` version are newer than Kiroshi's pins. Standalone `t3code-lib` releases that do not advance the target T3 Code version are skipped so Renovate handles them.
3. Otherwise it starts a thread in the Kiroshi project (`/workspace/t3code/kiroshi`) on Gemini Neon (`antigravity` / `gemini-4-neon`, `thought_level=high`). The thread plans the `@wyrd-company/t3code-lib` bump, release-input refresh, derivation and upstream compatibility checks, thin Desktop smoke check, and Intentional release as an epic, hands it off to a new top-level orchestrator thread via `t3_thread_launch`, and settles itself via `t3_thread_organize`. It notifies ntfy with the thread's link when the thread is newly created and waits for the planning turn via `t3-thread-wait` (`WAIT_SEC` defaults to 3600 seconds).
4. A failure of the handler itself, such as a prerelease replay, wrong tag prefix, failed GitHub lookup, missing or malformed pins, empty watch param, or failed or stalled planning run, notifies ntfy.

The planning thread registers its git operator by copying the registration of the thread named in the watch's `OPERATOR_SOURCE` param (`git operator set --from`), which is registered to boblangley. Change the param to hand the watch to another operator's thread.

A retry reuses the thread by title without sending a duplicate start notification. To start it again for a `t3code-lib` release:

```sh
release-watch replay kiroshi-t3code-stable t3code-lib@0.13.0
```

Test the handler with `tests/kiroshi-release/handler.sh`.
