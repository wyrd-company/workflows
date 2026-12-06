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
- `--store`: the memory store holding the branch. Without it the tool finds the store as memory-push does (the vault clone and every worktree of `/repos/memory.git`), and exactly one must have the branch checked out. For a branch no workspace holds, pass the Kaizen workspace's mirror (a `git clone --mirror`); a bare clone that is not a mirror is refused. The store's remote must have one URL, its push URL the same (no `pushurl` that differs), and no `url.*.insteadOf` or `url.*.pushInsteadOf` rule, in any scope its git calls read (system, global, includes, local, worktree), may match the remote's URL as configured or as expanded (ruling R165: the tool does not predict Git's URL rewriting); otherwise the store is refused (`store-push-url-differs`, `store-url-rewritten`). The tool fetches from, pushes to and reads back from that one URL. The store is read only once the lock is held. Every git call, and the guard, runs without the caller's `GIT_*` variables (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_CONFIG_*` and the rest), keeping only identity and transport, so a caller such as a git hook cannot point a call elsewhere.
- Commits and pushes are the caller's operator's: a Dagu step runs it under `as-operator`, a T3 thread under its registered operator.

## The steps

| Step | What it does | A refusal here |
| --- | --- | --- |
| 1 | Takes memory-push's lock (`MEMORY_PUSH_LOCK`), waiting up to `MEMORY_DELETE_LOCK_WAIT` seconds | Lock still held: refused for now |
| 2 | Fetches the branch into a ref of its own, looks through its whole history for a commit carrying `Kaizen-Action: <key>`, and reads the note at the fetched head by walking the exact path at both layouts (`notes/<id>.md`, `.mnemonic/notes/<id>.md`) tree by tree. That is all it reads before the guard answers | Fetch failed, or a shallow or partial store: refused for now. Anything at a note path but a regular file, a folder on the path that is not a folder, or the note at both paths: error, nothing changed |
| 3 | Asks the guard, `lifecycle.py may-delete`, at `--commit`, with the blob and any receipt it found, and holds its reply to the guard's contract (below) | The guard's answer: a terminal refusal (`blob-changed` at step 2, `kept-on-purpose` or `superseded` at step 3), a refusal for now (held by an open pull request, a lesson not settled, copies that disagree, sent and awaiting its receipt, not knowable), or invalid. A reply outside the contract: error |
| 4 | Only once the guard acts: reads every note of both folders and decides which name the deleted one (`relatedTo` below), then compares each note file's mode and bytes in the work tree with its index and HEAD entries, and reads the store's unpublished commits, against the note, every note whose `relatedTo` names it, and any changed note that names it or cannot be read. Any difference Git could report, a mode-only change included, is pending work. It never asks `git status`, so index bits that hide a change (assume-unchanged, skip-worktree) cannot hide it. It reads the store again after step 5, just before the push | A note entry that is not a regular file, or a `relatedTo` it cannot read: error, nothing changed. Pending work: refused for now, and neutral to the count |
| 5 | Builds the delete commit from the fetched head's raw objects through a temporary index: the note removed, each related note's `relatedTo` items naming it removed by byte offsets, and every other byte kept | The commit not as planned: error |
| 6 | Pushes that one commit to that one ref, at the remote's one URL, with `--force-with-lease=<ref>:<the head it was built on>`, so it lands only if the branch is still at the head the guard judged (removed, rewound and advanced alike are refused), with tag following off, then reads the branch back on GitHub. A refusal because the branch moved starts again at step 2 (`MEMORY_DELETE_ATTEMPTS`, default 5); a push with no answer, or one not read back, is settled by the next attempt's receipt lookup | Still moving, or no answer, after every attempt: refused for now. Refused for another reason (a hook, branch protection), or reported forced: error |
| 7 | Brings the store's branch to the new head as memory-push does: its own commits rebased in a throwaway worktree, the work tree moved with a two-way `read-tree` that keeps uncommitted files, the branch moved only if it has not moved. It pushes none of the store's own commits; memory-push does. The remote-tracking ref, or a mirror's branch, moves to the new head only from a commit below it: one already at or above it is `updated`, one moved elsewhere `branch-moved` | Never refuses: a store it could not move is reported in `store-update` and memory-push's next run moves it |

Its commit has the subject `forget: <title>` and the trailers `Kaizen-Delete: <note id>`, `Kaizen-Run: <run>` (the run in the key, the run whose disposition authorized it, ruling R144) and `Kaizen-Action: <key>`, the delete's receipt.

The lease is not a force: the commit's only parent is the head the lease names, so a push it lets through is a fast-forward, and a push reported as a forced update is an error.

### `relatedTo`

A note names the deleted one when mnemonic 1.0.0 reads it so: gray-matter's front matter, then mnemonic's `validateRelatedTo`, which keeps an item only when its type is one of `related-to`, `explains`, `example-of`, `supersedes`, `derives-from` and `follows`; an item of another type names nothing and is left in place. The notes are each notes folder's direct `.md` entries, as mnemonic lists them; a file below them is not a note. The tool decides without guessing at YAML. First, a front matter holding a character a YAML reader may take for a line break or refuse is refused, whatever it says (ruling R164): CR, NEL (U+0085), LS (U+2028), PS (U+2029), a BOM anywhere but the file's start, every other control character but TAB and LF, and bytes that are not UTF-8. mnemonic reads front matter with js-yaml 3.15.2, which follows YAML 1.2: it breaks lines at LF and CR and refuses non-printable characters (C0 controls but TAB, LF and CR; DEL; C1 controls but NEL; U+FFFE, U+FFFF); YAML 1.1 also breaks lines at NEL, LS and PS. The same refusal holds at step 4, where a pending note in such a form counts as naming the note. Then a front matter that holds no backslash, no YAML tag and no copy of the note id cannot name it, as no reading of it yields the id. Any other front matter must be made only of the lines mnemonic's writer (js-yaml through gray-matter) writes: a plain key with a one-line value (plain, single- or double-quoted and closed on its line, or `[]`/`{}`), a plain key with a block list of such values indented two spaces, a plain key with a block scalar indented two spaces, and `relatedTo:` with items `  - id: <id>`, `    type: <type>` and an optional `    vaultPath: <path>`, each plain; every key once, every line ending in `\n`. Anything else, such as an indented mapping, a value over several lines, a comment, a blank line, an explicit key, an anchor, a flow list or a carriage return in any line, is a refusal (`related-form-unknown`) and nothing is changed. The front matter is read as gray-matter reads it: after a byte-order mark and the opening `---` line (a language on that line is a refusal), up to the first `\n---`.

The tests take mnemonic's own reading as the oracle (`tests/memory-delete/oracle.mjs`, which runs mnemonic 1.0.0's gray-matter and `validateRelatedTo`): on hundreds of whole documents and their perturbations, the tool either refuses or reads what mnemonic reads, and an edit leaves mnemonic reading the same note less that relation; on notes mnemonic's writer wrote, the tool never refuses, and its edit is byte for byte what mnemonic would write without the relation.

The design says step 5 works in a throwaway worktree. The tool builds the same commit with a temporary index and `commit-tree`, so no checkout filter, attribute or sparse rule can change a byte and a killed run leaves no worktree registered in the store; `tests/memory-delete/test.py` checks the tree matches the same delete made by hand in a checked-out clone.

## What memory servers see

A mnemonic server started, or synced, after the delete no longer returns the note. A server that was already running keeps returning it from `recall` and `get` until its next `sync`, its own write or a restart: mnemonic 1.0.0 drops its session cache only on its own writes, on `sync` and on a branch switch, not when the branch's head moves under it, which is as true of memory-push's rebases (ruling R149). Its writes read the file, so `update` on the deleted note, or `relate` from or to it, fails with `No memory found` and writes nothing back. The tool has no handle on other sessions' servers and does not touch them.

## The guard's contract

The tool holds the guard's exit code and reply to one contract per decision (`GUARD_CONTRACT`), written from task 15's README (Lifecycle, The command) at kaizen 51192b8: every reply key present once and no other (a member repeated at any depth, NaN or trailing text puts the reply outside it), the `key` asked about, `kaizen` exactly the checkout and commit asked about, `ends`, `path`, `later`, `ref`, `tip`, `owed` and `unknown` null, `why` text, and for each decision the type, the null-ness and the value of `terminal`, `step`, `refusal`, `holds`, `unsettled`, `receipt` and `conflict`. A refusal for now has five shapes (held by pull requests, lessons not settled, copies that disagree, sent awaiting a receipt, not knowable). Each `holds` key must meet the pull-request key grammar of the records the guard read: the tool reads `$defs.pull-request-key.pattern` from `records/nightly-memory/schemas/common.schema.yml` at `--commit` and matches it as the records' checker does, and keeps no copy of it; a commit whose schema it cannot read that way makes a held reply an error (`kaizen-schema-unreadable`). `found` needs a receipt commit, the one the tool passed when it passed one, and with a receipt in hand only `found`, invalid or not knowable is an answer. Anything that does not meet exactly one contract is exit 1, before a commit is built.

## Replies

One JSON object on stdout, and the exit code of its decision. It names the `step` and a fixed `category` (`CATEGORIES` in the tool) and, when a git command failed, that command's subcommand in `git` and its exit code in `exit`. It never carries a record's values, a note's text or any command's output; neither does the notice, which names the note by its key, `n-<12 hex digits>`.

| Exit | `decision` | Means | The caller |
| --- | --- | --- | --- |
| 0 | `deleted` | The delete commit is pushed: `commit` | Records the receipt |
| 10 | `found` | A receipt already exists: `commit` | Records the receipt; does not ask again |
| 11 | `refuse`, `terminal: false` | Refused for now, at `step`, with its `category` (and at step 4 the number of `pending` paths) | Leaves the order open; tries again each hour |
| 12 | `refuse`, `terminal: true` | Refused for good at `step`: `refusal` is `blob-changed`, `kept-on-purpose` or `superseded` | Records the refusal; does not try again |
| 2 | `invalid` | The key, an option, or a record the guard rests on does not hold | Counts a failure |
| 1 | `error` | A tool error; nothing was pushed by this run | Counts a failure |

Any other exit, or output that is not one JSON object, is a tool error.

## The three-strike notice

Each order keeps a count in `MEMORY_DELETE_STATE` (default `~/.local/state/memory-delete`), under the lock (ruling R143):

| Reply | Count |
| --- | --- |
| The guard's exit 11; the guard not answering within `MEMORY_DELETE_GUARD_TIMEOUT` (600 s); fetch failed; push with no answer; shallow or partial store; lock wait timed out; branch still moving after every attempt | Adds one |
| Step 4's pending-work refusal | Neutral: neither adds one nor ends it |
| Any other reply: deleted, found, a terminal refusal, invalid, error | Ends it |

At three it sends one notice with `notify-send` (`MEMORY_DELETE_NOTIFY`), and the order stays open and is tried again each hour. A notice that fails is tried again on the next reply that does not end the count, counted or neutral. A count file that is not exactly `{"count": n >= 0, "notified": true|false}`, with no member repeated, or that says notified below three, is damaged: it is reset to a count of 0 before this reply is counted, the reply says `count-reset: damaged`, and the next three counted replies send the notice.

## Tests

`tests/memory-delete/test.py` runs without a network, with a stand-in guard (`stubs/guard/uv`) and a Git wrapper that injects faults (`stubs/git/git`): each refusal; the guard's contract, over more than 5,000 replies generated from a contract written apart from the tool's; the push's ref set against removal, rewinding, advancing and tags; the tree reads; `relatedTo` forms generated from quoting styles, escapes, spacing, CRLF and position, and whole documents checked against mnemonic's own reading and writing (class `Mnemonic`, skipped without node and mnemonic 1.0.0); pending work hidden by index bits, mode changes, renames, merges and the other layout; edits made while the guard answers or the commit is built; the count, damaged counts included; a marker in every source that must reach no output; and a model over seeded random histories of writers, the store's own commits and hidden edits, racing pushes and crashes, whose oracle derives every byte and the store's branch from the history alone. `MEMORY_DELETE_MODEL_SEEDS` sets how many histories (default 60). With `MEMORY_DELETE_KAIZEN` naming a Kaizen checkout, `RealGuard` runs the real guard at that checkout's HEAD, with records that make it act, find, refuse for good (changed, superseded, kept on purpose, recorded), hold for a pull request whose key names a file, find a lesson not settled, wait for a sent delete, and not know; uv runs offline from its cache. `MEMORY_DELETE_MNEMONIC` names mnemonic's package folder when it is not in the npx cache. The Git wrapper logs every git call that fails, with its error, to the world's `git-failures.log` (`MEMORY_DELETE_KEEP_TMP=1` keeps it). Every folder a run makes is under one parent made for the run, in `MEMORY_DELETE_TEST_ROOT` when set: remove a kept run's folders by that exact path, never by a wildcard that could reach another run's. The URL-rewriting cases cover the local, worktree, global and included scopes; the system scope is read by the same `git config` call but needs root to write, so no test sets it.

`tests/memory-delete/mutate.py` breaks each check in a scratch copy and runs the tests named for it, which must fail; a mutant that does not compile and import is invalid, and two broken on purpose check that. It runs 4 at a time at low priority.
