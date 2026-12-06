---
name: memory-delete
description: Use when a nightly memory delete order must be carried out, when a delete was refused or keeps failing, or when you call the delete tool from an order handler or a pull-request thread. Covers `memory-delete`'s arguments, its seven steps, its replies and exit codes, the three-strike notice, and how to read a refusal. Not for deciding whether a note should be deleted (the nightly memory run's verdicts) or pushing a store (memory-push).
---

# Memory delete

`bin/memory-delete` carries out one `delete` work order of the nightly memory run: it removes one note from its branch of `wyrd-company/memory`, with every `relatedTo` entry that names it, in the workspace whose store holds the branch. Its design is `deletes` in wyrd-company/kaizen's `docs/technical-designs/nightly-memory-processing.yml`; its guard is `records/nightly-memory/lifecycle.py may-delete` in the same repository, documented in `records/nightly-memory/README.md` (Lifecycle).

```sh
memory-delete delete/<branch>/<note id>/<blob>/<run> --kaizen <Kaizen clone> --commit <sha> [--store <dir>]
```

- `--kaizen` and `--commit`: the Kaizen clone and the commit whose orders the caller read. The guard reads every record from that commit's objects, so pass a full commit id, never a branch.
- `--store`: the memory store holding the branch. Without it the tool finds the store as memory-push does (the vault clone and every worktree of `/repos/memory.git`), and exactly one must have the branch checked out. For a branch no workspace holds, pass the Kaizen workspace's mirror (a `git clone --mirror`); a bare clone that is not a mirror is refused.
- Commits and pushes are the caller's operator's: a Dagu step runs it under `as-operator`, a T3 thread under its registered operator.

## The steps

| Step | What it does | A refusal here |
| --- | --- | --- |
| 1 | Takes memory-push's lock (`MEMORY_PUSH_LOCK`), waiting up to `MEMORY_DELETE_LOCK_WAIT` seconds | Lock still held: refused for now |
| 2 | Fetches the branch, looks through its whole history for a commit carrying `Kaizen-Action: <key>`, and reads the note's blob at the fetched head (`notes/<id>.md` or `.mnemonic/notes/<id>.md`) | Fetch failed, or a shallow or partial store: refused for now. The note at both paths, or not a plain file: error |
| 3 | Asks the guard, `lifecycle.py may-delete`, at `--commit`, with the blob and any receipt it found | The guard's answer: a terminal refusal (`blob-changed` at step 2, `kept-on-purpose` or `superseded` at step 3), a refusal for now (held by an open pull request, a lesson not settled, a key sent or in conflict, records not knowable), or invalid |
| 4 | Checks the store's unpublished commits and uncommitted, staged, untracked and ignored files against the note, every note whose `relatedTo` names it, and any pending file that names it | Pending work: refused for now, and neutral to the count |
| 5 | Builds the delete commit from the fetched head's raw objects through a temporary index: the note removed, each related note's entry lines removed and every other byte kept | A `relatedTo` form it does not know: error, nothing changed |
| 6 | Pushes the commit, never forced. A push GitHub refuses because the branch moved starts again at step 2 (`MEMORY_DELETE_ATTEMPTS`, default 5); a push with no answer is settled by the next attempt's receipt lookup | Still moving, or no answer, after every attempt: refused for now. Refused for another reason (a hook, branch protection): error |
| 7 | Brings the store's branch to the new head as memory-push does: its own commits rebased in a throwaway worktree, the work tree moved with a two-way `read-tree` that keeps uncommitted files, the branch moved only if it has not moved. It pushes none of the store's own commits; memory-push does | Never refuses: a store it could not move is reported in `store-update` and memory-push's next run moves it |

Its commit has the subject `forget: <title>` and the trailers `Kaizen-Delete: <note id>`, `Kaizen-Run: <run>` (the run in the key, the run whose disposition authorized it, ruling R144) and `Kaizen-Action: <key>`, the delete's receipt.

The design says step 5 works in a throwaway worktree. The tool builds the same commit with a temporary index and `commit-tree`, so no checkout filter, attribute or sparse rule can change a byte and a killed run leaves no worktree registered in the store; `tests/memory-delete/test.py` checks the tree matches the same delete made by hand in a checked-out clone.

## What memory servers see

A mnemonic server started, or synced, after the delete no longer returns the note. A server that was already running keeps returning it from `recall` and `get` until its next `sync`, its own write or a restart: mnemonic 1.0.0 drops its session cache only on its own writes, on `sync` and on a branch switch, not when the branch's head moves under it, which is as true of memory-push's rebases (ruling R149). Its writes read the file, so `update` on the deleted note, or `relate` from or to it, fails with `No memory found` and writes nothing back. The tool has no handle on other sessions' servers and does not touch them.

## Replies

One JSON object on stdout, and the exit code of its decision:

| Exit | `decision` | Means | The caller |
| --- | --- | --- | --- |
| 0 | `deleted` | The delete commit is pushed: `commit` | Records the receipt |
| 10 | `found` | A receipt already exists: `commit` | Records the receipt; does not ask again |
| 11 | `refuse`, `terminal: false` | Refused for now, at `step`, `why` (and `pending` at step 4, the guard's reply in `guard`) | Leaves the order open; tries again each hour |
| 12 | `refuse`, `terminal: true` | Refused for good at `step`: `refusal` is `blob-changed`, `kept-on-purpose` or `superseded` | Records the refusal; does not try again |
| 2 | `invalid` | The key, an option, or a record the guard rests on does not hold | Counts a failure |
| 1 | `error` | A tool error; nothing was pushed by this run | Counts a failure |

Any other exit, or output that is not one JSON object, is a tool error. The guard's own reply is checked against its documented contract (exit code, decision, key, commit, refusal and step) before the tool acts on it; a reply outside it is exit 1.

## The three-strike notice

Each order keeps a count in `MEMORY_DELETE_STATE` (default `~/.local/state/memory-delete`), under the lock (ruling R143):

| Reply | Count |
| --- | --- |
| The guard's exit 11; fetch failed; push with no answer; shallow or partial store; lock wait timed out; branch still moving after every attempt | Adds one |
| Step 4's pending-work refusal | Neutral: neither adds one nor ends it |
| Any other reply: deleted, found, a terminal refusal, invalid, error | Ends it |

At three it sends one notice with `notify-send` (`MEMORY_DELETE_NOTIFY`), and the order stays open and is tried again each hour. A notice that fails is tried again on the next counted reply.

## Tests

`tests/memory-delete/test.py` runs without a network, with a stand-in guard (`stubs/guard/uv`) and a Git wrapper that injects faults (`stubs/git/git`): each refusal, the guard's contract, the count, the `relatedTo` forms, the store update, and a model over seeded random histories of writers, the store's own work, racing pushes and crashes, whose oracle builds every expected byte from the history. `MEMORY_DELETE_MODEL_SEEDS` sets how many histories (default 60). With `MEMORY_DELETE_KAIZEN` naming a Kaizen checkout, `RealGuard` runs the real guard at that checkout's HEAD; uv runs offline from its cache.
