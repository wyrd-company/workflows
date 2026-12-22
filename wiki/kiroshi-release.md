# kiroshi-release

The release-watch handler for watch `kiroshi-t3code-stable` in `release-watches.yml`. A new stable T3 Code release (`vX.Y.Z`, no nightlies or mobile builds) starts it once. The watch uses `coalesce: newest`, so stable releases that arrive between two polls start it once, for the newest.

1. It rejects explicit prereleases (`PRERELEASE=true`) and non-`vX.Y.Z` tags (even on manual `release-watch replay`), then reads the latest stable T3 Code version pinned in `/workspace/t3code/kiroshi/main/release-inputs/*.json` (ignoring prerelease inputs and comparing versions semantically with `release-watch newer`), stopping when the upstream release is not newer.
2. Otherwise it starts a thread in the Kiroshi project (`/workspace/t3code/kiroshi`) on Gemini Neon (`antigravity` / `gemini-4-neon`, `thought_level=high`). The thread plans the release-input refresh, derivation and upstream compatibility checks, thin Desktop smoke check, and Intentional release, covering every stable release after the pin. It notifies ntfy with the thread's link immediately and then waits for the planning run via `t3-thread-wait` (`WAIT_SEC` defaults to 3600 seconds).
3. A failure of the handler itself, such as a prerelease replay, missing or malformed release inputs, an empty watch param, or a failed or stalled planning run, notifies ntfy.

The planning thread registers its git operator by copying the registration of the thread named in the watch's `OPERATOR_SOURCE` param (`git operator set --from`), which is registered to boblangley. Change the param to hand the watch to another operator's thread.

A retry reuses the thread by title. To start it again for a release:

```sh
release-watch replay kiroshi-t3code-stable v0.1.18
```

Test the handler with `tests/kiroshi-release/handler.sh`.
