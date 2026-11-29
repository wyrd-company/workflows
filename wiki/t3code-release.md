# t3code-release

The release-watch handler for watch `t3code-stable` in `release-watches.yml`. A new
stable T3 Code release (`vX.Y.Z`, no nightlies or mobile builds) starts it once. The
watch uses `coalesce: newest`, so stable releases that arrive between two polls start
it once, for the newest.

1. It reads the T3 Code version the client pins, `devDependencies.t3` in
   `/workspace/t3code/t3code-client/main/packages/t3code-lib/package.json`, and stops
   when the release is not newer (`release-watch newer`).
2. Otherwise it starts a thread in the t3code-client project (Claude Opus 5.5, high
   effort). The thread plans the client's update to that version as an epic and
   dispatches the epic to an orchestrator on Codex `gpt-6.2-sol` at high effort, which updates and
   releases the client, covering every stable release after the pin. It notifies
   ntfy with the thread's link.
3. A failure of the handler itself, such as a missing pin, notifies ntfy.

The planning thread registers its git operator by copying the registration of the
thread named in the watch's `OPERATOR_SOURCE` param (`git operator set --from`), which
is registered to boblangley. Change the param to hand the watch to another operator's
thread.

A retry reuses the thread by title. To start it again for a release:

```sh
release-watch replay t3code-stable v0.1.14
```

Test the handler with `tests/t3code-release/handler.sh`.
