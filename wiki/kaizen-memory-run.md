# kaizen-memory-run

The nightly memory run: every memory note added or changed on `wyrd-company/memory` since the last run is given one verdict, and the night is reported in a brief posted to the Kaizen forum, which the operator reads and acts on by hand. The run commits, pushes, files and deletes nothing. The technical design is `nightly-memory-processing` in the kaizen repository, and `dreaming-run` says how a run fails visibly.

The stages are the kaizen repository's code. Each step of this workflow runs `run/run.py` in a checkout of it, and that runs the stage's own command; the repository's [`run/README.md`](https://github.com/wyrd-company/kaizen/blob/main/run/README.md) says what each stage runs and needs. This workflow orders them.

## The steps

| Step | Stage |
| --- | --- |
| `code` | The kaizen checkout the run runs (`bin/kaizen-memory-run-code`) |
| `start` | The run, in Kaizen's record; its work folder |
| `collect` | The analysis store, with the memory saves the session summaries read |
| `heads` | The heads of every branch scanned |
| `news_feed` | GitHub events |
| `listing`, `session_summaries` | Every note to judge, with its origin and a summary of the session that saved it |
| `verdicts` | A verdict for each note |
| `brief` | The brief, posted; the run marked complete; the record backed up |

A stage runs only when the stages it needs ended done; otherwise it is skipped, and the run goes on. Every stage step continues when it fails, so the last step, `brief`, always runs: it posts the brief, marked failed when a stage failed, naming the stage and this Dagu run, and fails when a stage failed or the brief or the record's backup did not land. The run then ends failed, and the failure handler sends a notification with `notify-send`, naming the Dagu run.

The `collect` step takes turns with the [conversation loader](conversation-loader.md) and with `kaizen-collect`: a loader run stops for it, and it waits up to an hour for another collection.

## When it runs

Not scheduled: it is started by hand.

## Start a run

```sh
dagu start kaizen-memory-run                                                   # main of the kaizen repository
dagu start kaizen-memory-run -- KAIZEN=/workspace/kaizen/kaizen/worktrees/<branch>   # a branch's code, as it is
```

By default it runs `main` of the kaizen repository in the run's own clone, `/workspace/.kaizen-data/kaizen`: cloned on the first run, then reset to `origin/main` at each start. It stops when that clone is not a clean checkout of `main`. Any other checkout `KAIZEN` names runs as it is. Either way the run writes Kaizen's record, posts its brief to the Kaizen forum and backs the record up to the bucket. The verdict threads settle themselves; settle by hand any whose turn failed.

## What it needs

- `task` and `uv` on Dagu's path, and the kaizen checkout's Taskfile.
- The Wyrwood SSH agent, for ClickHouse; the Wyrwood vault socket, for the buckets, NATS and the model proxy.
- `t3`, for the verdict threads; `postplan` and `deck`, for the brief; `notify-send`, for the failure notice.

## Test

```sh
tests/kaizen-memory-run/run.sh
```

It runs this workflow in Dagu with a stand-in for `run/run.py` and for `notify-send`: the stages' order, a stage skipped when one it needs failed, the last step running after a failure and failing the run, the failure notice naming the run, the collection alone having its turn before the conversation loader, and a checkout the code step refuses.
