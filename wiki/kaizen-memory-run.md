# kaizen-memory-run

The nightly memory run: every memory note added or changed on `wyrd-company/memory` since the last run is given one verdict, and the night is reported in a brief posted to the Kaizen forum. For each lesson a verdict converts, the verdict thread that judged it starts a thread in the workspace and project that own the lesson's target; that thread raises the issue, and the pull request where one is due, and adds their links to the brief. The operator reads the brief and acts on the other verdicts by hand. The run itself commits, pushes, files and deletes nothing; the conversion threads raise the issues. The technical design is `nightly-memory-processing` in the kaizen repository, and `dreaming-run` says how a run fails visibly.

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
| `conversions` | The brief, posted, so it has its id; then a thread for each lesson to convert |
| `brief` | The brief, posted when `conversions` did not; the run marked complete; the record backed up |

A stage runs only when the stages it needs ended done; otherwise it is skipped, and the run goes on. Every stage step continues when it fails, so the last step, `brief`, always runs. The `conversions` step posts the brief before it starts any conversion thread, so the threads can add their links to it, and the run never uploads the page again: the page cannot show a failure of `conversions`. Until a lesson's thread adds its links, its place on the page says no issue is raised yet and that its thread is started once the brief is posted; a place still saying so the next day means its thread was not started or has not finished. When `conversions` did not post the brief, the last step posts it, marked failed when a stage failed, naming the stage and this Dagu run. The last step fails when a stage failed or was skipped, or the brief or the record's backup did not land; the run then ends failed, and the failure handler sends a notification with `notify-send`, naming the Dagu run. That notification and Kaizen's record, where the `conversions` stage's error names each lesson without a thread, are how a failure of `conversions` is reported.

## When it runs

Not scheduled: it is started by hand.

## Start a run

```sh
dagu start kaizen-memory-run                                                   # main of the kaizen repository
dagu start kaizen-memory-run -- KAIZEN=/workspace/kaizen/kaizen/worktrees/<branch>   # a branch's code, as it is
```

By default it runs `main` of the kaizen repository in the run's own clone, `/workspace/.kaizen-data/kaizen`: cloned on the first run, then reset to `origin/main` at each start. It stops when that clone is not a clean checkout of `main`. Any other checkout `KAIZEN` names runs as it is. Either way the run writes Kaizen's record, posts its brief to the Kaizen forum and backs the record up to the bucket. The verdict threads settle themselves, those with a lesson to convert after they have started its thread; settle by hand any whose turn failed, and any left open because `conversions` did not run. The conversion threads are independent: each stays open in its own workspace until its issue, and its pull request, are raised.

A branch's code must be pushed before its run: a conversion thread fetches `brief/link.py` from the kaizen repository at the commit the run ran.

## What it needs

- `task` and `uv` on Dagu's path, and the kaizen checkout's Taskfile.
- The Wyrwood SSH agent, for ClickHouse; the Wyrwood vault socket, for the buckets, NATS and the model proxy.
- A Kynes token, for the pull requests of the conversion threads: `kynes` on the path, and the token in the field `token` of `kv/workspace/kynes/kaizen-memory-run`, which the workspace's Wyrwood policy lets it read. An operator signs it in Kynes for the Dagu workflow `kaizen-memory-run`, with the grant `commit-as-bot` = `wyrd-company`, which may be passed on, and directives that say what a thread may do. The conversion threads then commit and push as their agents' GitHub Apps. Without the token, or once it is revoked in Kynes, each asks in Discord for an operator first; the run goes on.
- `t3`, for the verdict threads and the second message that starts the conversion threads; `postplan` and `deck`, for the brief, posted before the conversions; `notify-send`, for the failure notice.

## Test

```sh
tests/kaizen-memory-run/run.sh
```

It runs this workflow in Dagu with a stand-in for `run/run.py` and for `notify-send`: the stages' order, a stage skipped when one it needs failed, the last step running after a failure and failing the run, the failure notice naming the run, and a checkout the code step refuses, and the Kynes token given to the conversions stage alone, which runs without it when it cannot be read.
