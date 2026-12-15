# kaizen-memory-run

The nightly memory run: every memory note added or changed on `wyrd-company/memory` since the last run is given one verdict, its lessons vetted against their targets, every verdict and vetting decision reviewed, each note's disposition written, and the night reported in a brief posted to the Kaizen forum. The technical design is `nightly-memory-processing` in the kaizen repository, and `dreaming-run` says how a run fails visibly.

The stages are the kaizen repository's code. Each step of this workflow runs `run/run.py` in a checkout of it, and that runs the stage's own command; the repository's [`run/README.md`](https://github.com/wyrd-company/kaizen/blob/main/run/README.md) says what each stage runs and needs. This workflow orders them.

## The steps

| Step | Stage |
| --- | --- |
| `code` | The kaizen checkout the run runs (`bin/kaizen-memory-run-code`) |
| `start` | The run, in Kaizen's record, or a test run in a copy of it; its work folder |
| `collect` | The analysis store, with the memory saves the session summaries read |
| `routes` | Each catalog target's project, read through every T3 link |
| `pull_request_outcomes` | 1. Reconcile every unfinished pull-request action, and delete the notes its merge settled, committed and pushed as the operator |
| `heads` | 2. The heads of every branch scanned |
| `news_feed` | 3. GitHub events |
| `listing`, `session_summaries` | 4. Every note to judge, with its origin and the session that saved it |
| `verdicts` | 5. A verdict for each note |
| `vetting` | 6. Each target's lessons vetted |
| `review` | 7. Review, and each note's disposition, committed as the operator |
| `pull_requests` | 8. Every open pull request's order, pushed as the operator and sent to the dispatcher thread of the workspace that owns its target, which starts the thread that opens it; a test run lists the orders. Needs `routes` |
| `deletes` | 8. Every open delete, of every disposition, pushed and committed as the operator; a test run lists them |
| `issues` | 8. Issues and comments: every open one written, reviewed and filed; a test run files nothing |
| `links` | 9. The links to other environments that are unreachable or due to expire |
| `brief` | 10. The brief, posted; the run marked complete; the run report committed |

A stage runs only when the stages it needs ended done; otherwise it is skipped, and the run goes on. Every stage step continues when it fails, so the last step, `brief`, always runs: it posts the brief, marked failed when a stage failed, naming the stage and this Dagu run, writes the run report with the brief's delivery state, and fails when a stage failed or the brief, the report or the record's backup did not land. The run then ends failed, and the failure handler sends a notification with `notify-send`, naming the Dagu run. A night that never ran, or whose brief was not posted, is caught the same morning by the kaizen repository's GitHub Actions workflow `morning-record`, which opens an issue.

## When it runs

Not yet on a schedule: task 41 of the nightly-memory epic adds it, at 03:00 in the container's time, after `kaizen-collect`.

## Start a test run

A test run covers a window, by default the 24 hours before its start. It reads what a nightly run reads, works on a copy of Kaizen's record, starts its threads with no operator, carries out no effect, commits nothing, writes no cursor or heads of the nightly runs, and posts its brief to the Kaizen forum marked as a test.

```sh
dagu start kaizen-memory-run -- MODE=test                                       # the last 24 hours
dagu start kaizen-memory-run -- MODE=test SINCE=2026-12-10T08:00:00Z UNTIL=2026-12-11T08:00:00Z
dagu start kaizen-memory-run -- MODE=test KAIZEN=/workspace/kaizen/kaizen/worktrees/<branch>   # a branch's code
```

| Param | Sets |
| --- | --- |
| `SINCE`, `UNTIL` | The window, as RFC 3339 times |
| `KAIZEN` | The kaizen checkout whose code runs. A test run runs it as it is, so a branch's worktree tests that branch |
| `TEST_RECORD` | Where the copy of the record goes (default `/workspace/.kaizen-data/test-runs/<Dagu run>.sqlite`). It stays for a person to read, and holds notes: delete it when done |
| `TEST_STORE` | A scratch analysis store to keep from one test run to the next, so the next collects only what it lacks (default: one in the run's work folder, removed at its end). Never the analysis store |

The run's threads settle themselves; the brief names any left for a person, as one whose turn failed. Settle those by hand.

## Start a nightly run by hand

```sh
dagu start kaizen-memory-run
```

It runs `main` of the kaizen repository in the run's own clone, `/workspace/.kaizen-data/kaizen`: cloned on the first run, then reset to `origin/main` at each start. It stops when that clone is not a clean checkout of `main`. Its review and its run report are committed there and pushed to `main` as `HANDLE` (`as-operator`), and its record is backed up to the bucket. Its deletes run the delete tool the param `KAIZEN_MEMORY_DELETE` names, by default `/workflows/main/bin/memory-delete`; until go-live the tool is on this repository's `epic/nightly-memory` branch, and a run whose param names no tool records each delete's attempt and leaves it open.

## What it needs

- `task` and `uv` on Dagu's path, and the kaizen checkout's Taskfile.
- The Wyrwood SSH agent, for ClickHouse and the operator's pushes; the Wyrwood vault socket, for the buckets, NATS and the model proxy.
- `t3`, for the threads and the links; `postplan` and `deck`, for the brief; `notify-send`, for the failure notice.

## Test

```sh
tests/kaizen-memory-run/run.sh
```

It runs this workflow in Dagu with a stand-in for `run/run.py` and for `notify-send`: the stages' order, a stage skipped when one it needs failed, the last step running after a failure and failing the run, the failure notice naming the run, and a mode the code step refuses.
