# kaizen-collect

Collects every finished UTC day of agent exchanges that is not yet collected, from ClickHouse into the Kaizen analysis store and the private archive bucket. No model runs in it.

The collection code is in the kaizen repository's `collect/` folder, whose README describes the store. This workflow schedules it.

## When it runs

Nightly at 01:00 in the workspace's timezone, America/Los_Angeles. That is 09:00 UTC in winter and 08:00 UTC in summer. A UTC day is collected eight or nine hours after it ends, which leaves time for rows that arrive late. A night that fails or is missed needs no rerun: the next run collects every day that is still missing.

## Taking turns with the conversation loader

The collection runs through `conversation-loader-turn`, so that the [conversation loader](conversation-loader.md) and it never ask the ClickHouse server at the same time. A loader run that is under way stops, or is killed. When the last one left something running on the server, the collection waits for its end, 15 minutes at most, and then goes ahead and says so in its error output. It also waits up to an hour for another collection, such as that of `kaizen-memory-run`. When there is no loader, none of this happens, and what is collected is the same either way.

## Run it by hand

```sh
dagu start kaizen-collect                       # every missing day
dagu start kaizen-collect -- DAY=2026-01-02     # that day again
```

## What it needs

- The kaizen repository's main checkout at `/workspace/kaizen/kaizen/main`. The run fast-forwards it when it is a clean checkout of `main` and fails when that update fails. Any other checkout runs as it is, with a line saying so. The step's error output names the commit that ran.
- The Wyrwood SSH agent, for the ClickHouse identity.
- The Wyrwood vault socket, for the bucket's key.
- `uv`, which fetches DuckDB on first use.
- The password of `conversations_writer` in OpenBao, only when a loader run was killed. Without it the collection goes ahead.

## Reading a run

The step prints one JSON line for each day, with its row counts and data gaps, and a last line listing the days collected, the day that failed and the days not reached. A run stops at the first day that fails, and the next run starts there.

## Test

```sh
tests/kaizen-collect/run.sh
```
