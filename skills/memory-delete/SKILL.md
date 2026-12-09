---
name: memory-delete
description: Use when the nightly memory run deletes a note, or when a delete it reported was refused or failed. Covers `memory-delete`'s arguments, its exit codes and replies, and its one known limit. Not for deciding whether a note should be deleted (the nightly memory run's verdicts) or pushing a workspace's memory store (memory-push).
---

# Memory delete

`bin/memory-delete` deletes one note from one branch of the nightly memory run's mirror of `wyrd-company/memory`, but only when the lifecycle guard, `records/nightly-memory/lifecycle.py may-delete` in wyrd-company/kaizen, says `act` for the exact blob that was judged. It removes every `relatedTo` entry naming the note from the branch's other notes, commits with a `Kaizen-Action: <key>` trailer, and pushes with a lease on the head the guard judged. If the branch moved meanwhile, it starts again, up to 5 times. A rerun finds the earlier delete by its `Kaizen-Action` trailer and does not delete again.

```sh
memory-delete delete/<branch>/<note id>/<blob>/<run> --kaizen <Kaizen checkout> --commit <sha> --store <mirror> [--pulls <file>]
```

- `--kaizen` and `--commit`: the Kaizen checkout and the full commit id whose records the guard reads.
- `--store`: the run's mirror (`git clone --mirror`). Anything else is refused.
- `--pulls`: passed to the guard, for tests.

Commits and pushes are made as whoever runs it. The caller's `GIT_*` variables, other than identity and SSH, are dropped from every git call and from the guard.

A note in a `relatedTo` form other than the one mnemonic writes, or whose front matter holds a control character other than TAB and LF, is refused when it holds the note's id, and nothing is changed. A note whose front matter does not hold the id is skipped.

## Replies and exit codes

It prints one JSON object with the `decision`, the `step`, a `category`, and for a git command that failed its subcommand (`git`) and exit code (`exit`).

| Exit | `decision` | Means |
| --- | --- | --- |
| 0 | `deleted` | The delete commit is pushed: `commit` |
| 10 | `found` | An earlier delete exists: `commit` |
| 11 | `refuse`, `terminal: false` | Refused for now (`category` says why); try again on a later run |
| 12 | `refuse`, `terminal: true` | Refused for good: `refusal` is `blob-changed`, `kept-on-purpose` or `superseded` |
| 2 | `invalid` | The arguments, or a record the guard reads, do not hold |
| 1 | `error` | A tool error, or a guard reply that fails the tool's checks; nothing was pushed by this run |

## Known limit

mnemonic takes no lock, and the tool cannot see a workspace's unpublished memory commits. A relation to the note that a workspace's mnemonic writes around the time of the delete is published by memory-push afterwards and points at a note that no longer exists. The next run's listing sees the changed note and judges it again.

## Tests

`tests/memory-delete/test.py` runs against temporary repositories with a stand-in guard (`stubs/guard/uv`). Its fixtures are notes mnemonic 1.0.0 wrote, naming the deleted note with each of the six relation types. With `MEMORY_DELETE_KAIZEN` naming a Kaizen checkout, `RealGuard` runs the real guard at that checkout's HEAD.
