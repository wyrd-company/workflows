# conversation-loader

One run of the conversation loader. It brings the conversation store on the ClickHouse server up to date with what Xolotl recorded, so that every agent can search past conversations. It publishes the redacted messages first, then calls Xolotl to embed them for search by meaning. Every embedding request requires zero data retention.

The loader is the kaizen repository's code, in `conversations/loader/`, and [its README](https://github.com/wyrd-company/kaizen/blob/main/conversations/loader/README.md) says what a run does and what its report means. The technical design is `conversation-store` in the same repository. This workflow runs the loader in turn with collection and with the withdrawal of a secret.

**It runs every 15 minutes.** A run that is due while another is under way is skipped.

## Is the store up to date?

1. When did a run last finish, and how did the last one end?

   ```sh
   jq '{outcome, why, ended, "last finished", embedder: .steps.embedder}' /workspace/.kaizen-data/conversation-store/last-run.json
   ```

   Check that `last finished` is recent. Collection takes its turn starting at 09:00 UTC in winter and 08:00 UTC in summer (01:00 in Los Angeles). Once the initial load is over, a run should normally finish within half an hour of the previous one. When there is no such file, no run has done anything in this workspace.

2. Is any work outstanding? This counts the exchanges that are older than half an hour and that no run has read yet, those that are stored in parts included. It reads as the loader's account, because no other one sees what was read, and `readonly=1` keeps it from changing anything.

   ```sh
   bao kv get -field=password kv/homelab/clickhouse/conversations_writer | sed 's/.*/header = "X-ClickHouse-Key: &"/' |
     curl --silent --show-error --fail-with-body --config - -H 'X-ClickHouse-User: conversations_writer' \
       'https://clickhouse.internal:8443/?readonly=1' --data-binary "
         SELECT count(DISTINCT id) FROM (SELECT id, started_at FROM xolotl.exchanges UNION ALL SELECT id, started_at FROM xolotl.exchange_parts)
         WHERE started_at < now() - INTERVAL 30 MINUTE
           AND id NOT IN (SELECT toUUIDOrZero(id) FROM conversations_work.records WHERE source = 'xolotl')"
   ```

   The answer is 0, or the number of those that are `waiting for a part`, which the next check shows. A run that finishes has also published what it read, so with 0 here and a recent `last finished` the store is up to date.

3. Is there anything that the runs cannot load?

   ```sh
   jq '.steps.loader | {exchanges, hidden, failed}' /workspace/.kaizen-data/conversation-store/last-run.json
   ```

   Nothing is missing when `hidden` and `failed` are empty and `exchanges` counts none as `failed` or `waiting for a part`. See [When something cannot be loaded](#when-something-cannot-be-loaded).

How far the store is behind shows when you compare the newest exchange with the newest message that a search can find. This is only a sign of a lag: the two can agree while older exchanges are outstanding, so it does not replace the second check. The script is that of the `clickhouse` skill. It also sets up the key that the other command needs.

```sh
sh ~/.claude/skills/clickhouse/scripts/chq.sh "
  SELECT max(started_at) FROM (SELECT started_at, client_endpoint FROM xolotl.exchanges UNION ALL SELECT started_at, client_endpoint FROM xolotl.exchange_parts)
  WHERE client_endpoint LIKE '%/messages' OR client_endpoint LIKE '%/responses'"
ssh -T -p 9022 -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/clickhouse-read.pub conversations_reader@clickhouse.internal \
  "SELECT max(at) FROM conversations.current_messages WHERE source = 'xolotl'"
```

## When it is not

Each run goes on where the last one stopped, so nothing has to be repaired or loaded again by hand: once the cause is gone, the next run catches up. `why` in `last-run.json` and the last line of the step's error output name the cause:

| `why` | What it means, and what to do |
|---|---|
| `a collection has its turn` | Ordinary. The next run goes on. |
| `it was asked to stop` | Someone stopped it, or a withdrawal did. The next run goes on. |
| `there is no loader in …` | The checkout named by `KAIZEN` has no `conversations/loader/`. |
| `the password … cannot be read`, `… is not set up on the server …` | The store's account, its password or its tables are missing. `conversations/setup/homelab.md` in the kaizen repository sets them up, and an operator has to do it. |
| `… ClickHouse cannot be reached …` | The run has waited 15 minutes for the server. See whether it is up: `curl https://clickhouse.internal:8443/ping`. |
| `after 900 seconds, it is not certain that no statement …` | A loader run or a withdrawal that was killed left a statement on the server that has not ended in 15 minutes. A run that meets this when it begins takes no run number. The next one waits for it again. When that repeats, an operator has to end the statement on the server. |
| `after 900 seconds, it is not certain that no delete …` | The same for a delete, such as one of a withdrawal. |
| `the loader was killed and has not ended …` | A process of the loader cannot be ended. No other loader or withdrawal starts beside it, so each says `nothing done` or fails until it is gone. `pgrep -af 'conversations/loader/(load|embed).py'` finds it. When it does not go by itself, the workspace has to be restarted. |
| `a delete in the conversation store keeps failing …` | See [A delete that keeps failing](#a-delete-that-keeps-failing). |
| `… RulesFault: …` | The scanner of this checkout has no number of its own for its rules, or the store is at a later one. See "The rules and their number" in the loader's README. |
| `… SuppressedFault: …` | A withdrawn value in the store is one that the scanner cannot look for. The message names the row to delete. |
| `the embedder did not finish: …` | Published messages remain searchable by keyword. See `steps.embedder.fault` in `last-run.json` for an OpenBao key error, a failed Xolotl request, or an answer the embedder refused. The next run embeds only texts whose vectors are still missing. |
| `… did not finish: …` and anything else | A fault of the server or the loader. `steps.loader.fault.where` in `last-run.json` names the lines of code. |

When `last-run.json` is old and no run has failed, no run was started. Look at the runs in Dagu, or with `dagu history --config /etc/dagu/config.yml conversation-loader`. A step whose error output says `nothing done` met a collection, a withdrawal or another run that had its turn.

## Start and stop it by hand

```sh
dagu enqueue --config /etc/dagu/config.yml /workflows/local/dags/conversation-loader.yml
dagu enqueue --config /etc/dagu/config.yml /workflows/local/dags/conversation-loader.yml -- KAIZEN=/workspace/kaizen/kaizen/worktrees/<branch>
dagu stop --config /etc/dagu/config.yml /workflows/local/dags/conversation-loader.yml
```

Use `enqueue`: `dagu start` and the page's Start button do not wait for the queue. The checkout runs as it is. `main` is kept up to date by the workspace's own update workflow, and by nightly collection.

A run can be stopped at any time. It ends within about a minute.

The first run of the embedder has all published history to process. The search trial's sample took 85 seconds with up to 16 simultaneous requests. Scaled to the estimated full history, this is about 2 hours 10 minutes of embedding with the workflow's one request at a time. The launcher allows six hours for publishing and embedding together, and Dagu allows another half hour for the workflow to end. If the first run is cut off, the next one resumes from the texts whose vectors were stored together.

## What a person is told

`conversation-loader-tell` sends the messages about runs that happened, with `notify-send`:

| What happened | When it is told |
|---|---|
| A run failed | At once. The same cause is told again once a day at most, while it lasts or when it comes back. |
| Exchanges that could not be read, sessions that could not be published, or texts the embedding service refused | After the problem lasts an hour, with one message a day at most. After that, when the count grows or once a week. The message gives counts and fixed reasons. |
| A run was stopped, or it was not its turn | No run failure alert. Publishing notices still follow their usual schedule when the publisher finished. |

These notices do not make a run fail. Once the publisher finishes, its notices follow their usual schedule even if embedding fails or is stopped. A refused text stays searchable by keyword and the embedder tries it again on each run. With a 15-minute schedule, a persistently refused 1,000-token input could be submitted 96 times a day. At 0.20 US dollars per million tokens that is about 0.02 US dollars a day if all those input tokens are billed. A service check and successful requests made while isolating a refusal can add billable tokens. Use the count in `last-run.json` and the Xolotl service logs to investigate. If the repeat submissions need to stop during investigation, pause the loader's automatic runs and resume them once the service or input is corrected. The messages hold counts and reasons and no name of a session, as they pass through a public service. A run that failed also starts the triage of failed runs, as in every workflow.

A loader that stops finishing without failing, because its runs never start, are always skipped or are always stopped, is told by [conversation-loader-watch](conversation-loader-watch.md). It cannot report when Dagu or the workspace is down.

## When something cannot be loaded

`last-run.json` names each session under `hidden` or `failed`, with the reason and the run since which it is so, and counts the exchanges by reason. The loader's README explains the reasons, and how to find a session whose name is given as `sha256:…`.

- `hidden`: searches no longer find the session, because it could not be scanned for secrets. The usual cause is a text that the scanner refuses. To let it in, the scanner has to change.
- `failed`: searches find what the session held before. It is a fault in the loader, or the session needs more memory than the account may use.
- `exchanges`, `failed: …`: the exchange is not in the store. A reader has to learn its form, or it is broken for good. What is broken for good stays in the report, and is told once a week.
- `exchanges`, `waiting for a part`: a part of a large exchange has not arrived yet. When it never comes, the exchange stays out of the store.

These are the kaizen repository's to fix. Raise an issue there with the reason and the counts. Do not copy the name of a session or any text from one into it.

## A delete that keeps failing

The server tries a delete that failed again and again until somebody removes it, and every later delete in the same table fails with it. The loader does not run in the meantime. Collection goes past it. Only an administrator of the ClickHouse server can see to it, so ask an operator:

```sql
SELECT table, mutation_id, command, latest_fail_reason FROM system.mutations
WHERE database IN ('conversations', 'conversations_work') AND NOT is_done;

KILL MUTATION WHERE database = '…' AND table = '…' AND mutation_id = '…';
```

`latest_fail_reason` can quote a conversation, so it does not go into an issue or a log. Once the cause is gone and the delete is removed, the next run does what is left of it.

## Taking turns

`conversation-loader-turn` starts the loader, every collection and every withdrawal. Its first lines describe the lock files. In short:

- **The loader and a collection** never work at the same time. `kaizen-collect` and the collection step of `kaizen-memory-run` run through this script. A loader run that is under way stops when a collection comes, and is killed when it does not. The collection begins once the server has nothing left of the loader.
- **A collection never misses its night because of the loader.** It waits 15 minutes at most for what the loader left on the server, and then goes ahead and says so in its error output. It goes past a delete that has failed. When no loader ran since the last turn, it asks the server nothing.
- **The loader and a withdrawal** never work at the same time either, as each takes a run number. They share Dagu's queue `conversation-store`, which runs one workflow at a time, and a lock file, as the queue does not hold back a run that is started by hand or by the schedule. A withdrawal whose turn comes stops a loader run that got in before it. Each first closes the ClickHouse sessions of the last loader run and of the last withdrawal, so that nothing which one of them sent takes effect any more. When the server does not confirm that, it takes no run number and fails. A collection and a withdrawal do not wait for each other.
- **The command that does the work has the locks**, so it keeps them when the script around it is killed.

Its files are in `/workspace/.kaizen-data/conversation-store`. They outlive a restart of the container. Leave the lock files there: a lock ends with its process, whatever became of that.

## What it needs

- The kaizen checkout, by default `/workspace/kaizen/kaizen/main`.
- The Wyrwood vault socket, for the password of `conversations_writer` at `kv/homelab/clickhouse/conversations_writer` and the workspace's Xolotl embedding key at `kv/xolotl/keys/devcontainer/kaizen`. The launcher supplies the key only to the embedder.
- `uv`, which fetches the secret scanner on first use, and `notify-send`.
- Memory for four scanner processes. Each takes about 170 MiB with ordinary texts, and up to 768 MiB with the longest that it accepts, so 3 GiB at the very most. They run at a low priority, as they keep four cores busy during the first load.

## Test

```sh
KAIZEN=<a kaizen checkout with the loader> CLICKHOUSE_BINARY=<ClickHouse 26.8.37.168> tests/conversation-loader/run.sh
```

The suite starts two local ClickHouse servers at a time by default. It runs this workflow and `kaizen-collect` in its own Dagu, starts the loader and collections in every order, interrupts a run during an embedding request, and runs the commands of this page that look at the server. The embedding service and notifications are stand-ins.
