# conversation-withdrawal

Withdraws a leaked value, such as a password or a token, from the conversation store. Every conversation that shows the value is hidden from search at once. The loader's next run brings these conversations back with `[redacted:suppressed]` in place of the value, and cuts it from everything that is loaded later.

**It hides the value from search and does not make it secret again.** The recorded exchanges and the backups still hold it, so replacing the credential comes first.

## Withdraw a value

1. **Replace the credential** where it is used, and revoke the old one. From then on the value is worth nothing, wherever it still stands.
2. Have the value at hand as it really is: whole, without quotes around it and without a backslash that only escapes a character. It needs at least 8 characters. A shorter one would take ordinary words and numbers out of every conversation with it, so for a PIN or a short password, replacing it is all there is to do.
3. Run the command in a terminal of the Kaizen workspace, and paste the value where it asks. It is not shown.

   ```sh
   /workflows/local/bin/conversation-withdrawal
   ```

   A value of several lines, such as a private key, comes from a file. Delete the file afterwards.

   ```sh
   /workflows/local/bin/conversation-withdrawal < <file>
   ```

4. Wait for its answer, which usually takes a minute or two. A loader run that is under way is stopped for it, and the next one goes on from there.

**Through an agent in T3 Code:** never write the value in the chat, as the chat is recorded like any other conversation. Ask the agent to withdraw a leaked value as this page says. The agent opens a private card with `request_secret` and `delivery: "file"`, you type the value there, and the agent runs `/workflows/local/bin/conversation-withdrawal < "$file"`.

## What it answers

| It says | What it means | What to do |
| --- | --- | --- |
| `Withdrawal 41. 3 sessions are hidden …` | Done. Nobody finds the value by searching any more | Nothing. The conversations are back after the loader's next run |
| `No conversation holds the value …` | It was not in the store, or it was not exact | Compare it with what you saw, without quotes, spaces or backslashes that do not belong to it, and give it again if it was wrong |
| `The value was withdrawn before …` | Done earlier, and nothing shows it now | Nothing |
| `nothing was withdrawn …` | The value was refused or not kept, for the reason it gives. Nothing has changed | Run the command again, with a value that it can take |
| `the run … has failed. … The request still holds the value …` | It stopped on the way. The value waits in a private file | [Finish or drop it](#when-a-run-fails) |

The command ends with exit status 0 only for the first three. The run goes on when you leave the command, and a run that fails sends a notification.

## What still holds the value

| Where | Who can read it | For how long |
| --- | --- | --- |
| The recorded exchanges, `xolotl.exchanges` and `xolotl.exchange_parts` | Every workspace, through the read-only account | Without limit |
| `conversations_work.items`, where the loader keeps each text as it was recorded | The loader and the server's administrator | Without limit, also when the exchange is deleted |
| `conversations_work.suppressed`, the list of withdrawn values | The loader and the server's administrator | Without limit, as the loader cuts the values on it from what it loads |
| The daily backup of the whole server, in Backblaze B2 | Whoever has the backup key | Each backup is deleted after about 100 days. But every new one holds all of these tables again, and the value with them |
| The harness's own session files, and any other place it was pasted into | Whoever can read them | Until they are deleted |

The messages that showed the value are taken off the server's disk by the run itself, and the server deletes the files it replaced about eight minutes later. Backups from before still have these messages too.

Nothing takes a single value out of a backup, and this workflow leaves the exchanges, `items` and `suppressed` as they are. That is why the credential has to be replaced.

**When the value cannot be replaced**, deleting the exchanges is not enough. `conversations_work.items` and `conversations_work.suppressed` still hold it then, and so does every later backup of them. The backups are free of it about 100 days after the value has gone from all of these tables. No workflow does this yet, and it has a price: the loader can no longer publish a conversation whose text is gone from `items`, so that conversation stays hidden. The row in `suppressed` has to go last, as without it the value is shown again if it is ever loaded again. Withdraw the value first, so that nobody finds it by searching, and then open an issue in the kaizen repository that asks for the deletion, without the value in it.

## When a run fails

The notification and the command give the id of the request. Its value waits in a file that only the workspace's account can open. Nobody needs to look into that file.

```sh
/workflows/local/bin/conversation-withdrawal waiting        # which requests still hold a value
/workflows/local/bin/conversation-withdrawal retry <id>     # do it again, with the value it has
/workflows/local/bin/conversation-withdrawal discard <id>   # delete the value without withdrawing it
```

The command says why, and so does the run's log on the [workflows page](https://workflows.kaizen.wyrd.internal). Neither ever holds the value.

| The reason | What it means | What to do |
| --- | --- | --- |
| `the password of conversations_writer cannot be read`, or `The store is not set up on this server` | The conversation store has not been set up yet, or this workspace may not write to it. Nothing was withdrawn | Discard the request, and give the value again once the store is there |
| `the value is hidden and still on the server's disk` | Nobody finds it any more, but its messages were not deleted | Retry |
| `… sessions still show the value` | Something published them during the run | Retry |
| `there is no value for this run` | The command was stopped before it handed the value over, or the run was started by hand. Nothing was withdrawn | Run the command again |
| `another process holds the lock of the run numbers` | A loader or another withdrawal did not end. Nothing was withdrawn | Retry |
| `it is not certain that no statement runs any more …` | The server did not confirm within 15 minutes that an earlier run has ended there. Nothing was withdrawn | See whether the server is up: `curl https://clickhouse.internal:8443/ping`. Then retry |
| `… SESSION_NOT_FOUND …` | A later run took this one for dead and closed its connection to the server | Retry |

## When it was the wrong value

A withdrawn value that is ordinary text, such as a web address, is cut from every conversation. To take it back, ask an agent in the Kaizen workspace for these two steps, with the number of the withdrawal:

1. Delete the row with that number from `conversations_work.suppressed`, as `conversations_writer`.
2. Add a line with the next number and the same fingerprint to `conversations/loader/rules_versions.txt` in the kaizen repository. The loader then publishes every conversation again, with the text.

## How it works

The command asks Dagu for a run of this workflow and then gives a private file the id of that run as its name, below `/workspace/.kaizen-data/conversation-store/withdrawals`. Dagu knows the id alone, so its history, its logs and the arguments of its processes never hold the value. The run opens the file with its own id and no other, and deletes it when the withdrawal finished. A run without a file fails and changes nothing, so starting this workflow from Dagu's page does nothing. Before it fails it takes the name itself, for an empty file, so that no value can come once nobody waits for it. Such empty files may stay in the folder.

The run shares the queue `conversation-store` with [conversation-loader](conversation-loader.md) and runs under `conversation-loader-turn withdrawal`, which keeps the loader away until it has ended. What a stopped or killed run still had on its way to the server is refused there, once the next run has begun. The withdrawal itself is [`conversations/loader/withdraw.py`](https://github.com/wyrd-company/kaizen/blob/main/conversations/loader/withdraw.py) in the kaizen repository's main checkout. It finds a value as it is and as JSON escapes it, in every generation of a conversation. One row on the server's list of withdrawn values is what hides them all.

It has no schedule. It needs `uv`, the kaizen repository at `/workspace/kaizen/kaizen/main`, and the password of `conversations_writer`, which comes through the Wyrwood socket.

## Test

```sh
KAIZEN=<a kaizen checkout> CLICKHOUSE_BINARY=<clickhouse 26.8.37.168> tests/conversation-withdrawal/run.sh
```

It withdraws made-up values with a Dagu and a ClickHouse of its own, and then looks for them in everything that Dagu wrote and in every process.
