# conversation-loader-watch

Tells a person when the conversation loader has stopped finishing runs. The [conversation-loader](conversation-loader.md) alerts speak for a run that happened, so they say nothing when runs never start, are always skipped or are always stopped.

**It runs every hour**, at 7 minutes past. It calls `conversation-loader-watch`, which reads `last-run.json` in `/workspace/.kaizen-data/conversation-store` and never writes it. A run that was missed is not made up for, and it waits in no queue, so a stuck `conversation-store` queue does not hold it back.

## When a person is told

A message goes out with `notify-send` when `last finished` is more than three hours old, or when `last-run.json` is missing, cannot be read or has no `last finished`.

- It stays silent when the last recorded run failed and ended within the last three hours, because `conversation-loader` tells that itself.
- While this lasts it tells once a day at most. A run that finishes ends that, so a new stop is told at once. When it told is in `told-stopped.json`, beside `last-run.json`.
- When the message cannot be sent, the run fails, which starts the triage of failed runs, and the next run tries again.

The message says since when no run has finished and names this page. It holds no name of a session and no text of a conversation, as it passes through a public service.

**It cannot report when Dagu or the workspace is down**, as it does not run then.

## When you are told

1. See how the last run ended: `jq '{outcome, why, started, ended, "last finished"}' /workspace/.kaizen-data/conversation-store/last-run.json`.
2. See whether runs start: `dagu history --config /etc/dagu/config.yml conversation-loader`, or the runs in Dagu. Look for a suspended workflow, a queue `conversation-store` that does not move, and runs that say `nothing done`.
3. [When it is not](conversation-loader.md#when-it-is-not) says what each `why` means and what to do.

## Try it

`STATE` names the loader's state folder. The script writes `told-stopped.json` there, and sends a real message when that folder calls for one, so an empty temporary folder sends one:

```sh
dagu enqueue --config /etc/dagu/config.yml /workflows/local/dags/conversation-loader-watch.yml -- STATE="$(mktemp -d)"
```

## Test

```sh
python3 -B tests/conversation-loader/watching.py
```

`notify-send` is a stand-in, and the workflow runs in a Dagu of its own. `tests/conversation-loader/run.sh` runs these tests too.
