# t3code-release

The release-watch handler for watch `t3code-stable` in `release-watches.yml`. A new stable T3 Code release (`vX.Y.Z`, no nightlies or mobile builds) starts it once. The watch uses `coalesce: newest`, so stable releases that arrive between two polls start it once, for the newest.

1. It reads the T3 Code version the client pins, `devDependencies.t3` in `/workspace/t3code/t3code-client/main/packages/t3code-lib/package.json`, and stops when the release is not newer (`release-watch newer`).
2. Otherwise it starts a thread in the t3code-client project (Claude Opus 5.5, high effort). The thread registers and confirms its git operator first, plans the client's update to that version as an epic, hands it off to a new top-level orchestrator thread on Codex `gpt-6.2-sol` at high effort via `t3_thread_launch`, settles itself via `t3_thread_organize`, and ends its reply with a structured `RESULT:` line (`handed_off` with `orchestrator_thread_id`, `skipped` with `reason`, or `failed`). It notifies ntfy with the thread's link when a new thread is created, resumes an open reused thread if its previous turn ended unsuccessfully without a pending request, waits via `t3-thread-wait` with `READ_RESULT: "true"` (`WAIT_SEC` defaults to 3600 seconds), and verifies that the planner confirmed a handoff or skip.
3. A failure of the handler itself, such as a missing pin, empty watch param, failed or stalled planning run, or a reply that does not confirm a handoff or skip, notifies ntfy.

The planning thread registers its git operator by copying the registration of the thread named in the watch's `OPERATOR_SOURCE` param (`git operator set --from`), which is registered to boblangley. Change the param to hand the watch to another operator's thread.

A retry or replay reuses an open (unsettled) planner thread by title without sending a duplicate start notification — leaving an active or already-confirmed planner undisturbed and sending a resume turn only if its previous turn ended unsuccessfully (with no pending request). If the earlier planner has already settled and the pin still qualifies, a replay starts a new planner thread (and notifies), which registers its git operator first and resumes handoff if a planned epic has no orchestrator or skips if orchestrated work already exists. To start it again for a release:

```sh
release-watch replay t3code-stable v0.1.14
```

Test the handler with `tests/t3code-release/handler.sh`.
