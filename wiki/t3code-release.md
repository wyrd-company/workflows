# t3code-release

The release-watch handler for watch `t3code-stable` in `release-watches.yml`. Each
stable T3 Code release (`vX.Y.Z`, no nightlies or mobile builds) starts it once.

1. It dispatches the devcontainers repository's `T3 Code upstream` workflow
   (`.github/workflows/t3code-upstream.yml`) with the release's version. The workflow
   starts that version under the t3code-server feature and checks that it serves.
2. When the workflow does not succeed, it starts a thread in the devcontainers
   project (gpt-6.1-terra, high effort) to find the cause, fix the feature and
   prepare a release, and notifies ntfy with the thread's link. The thread has no git
   operator; it asks in Discord for one before committing.
3. A failure of the handler itself notifies ntfy.

A retry reuses the thread by title. To test a release again:

```sh
release-watch replay t3code-stable v0.1.14
```
