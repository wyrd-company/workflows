# memory-push

Pushes every memory store in the Kaizen workspace to GitHub each night, so the nightly Kaizen run can read every project's memories from the remote.

Mnemonic's `mutationPushMode` is `main-only`: only the shared vault's `main` branch is pushed when a memory is saved. Every project's branch commits locally and stays there until this runs. Kaizen's own store had five commits that had never been pushed.

## When it runs

Nightly at 00:30 UTC (Dagu schedules in UTC), half an hour before `kaizen-collect` starts. A night that fails or is missed needs no rerun: the next run pushes everything still ahead.

## What it does

The shared sub-DAG `memory-push-run` in workflows main runs `bin/memory-push` (`/workflows/main/skills/memory-push/SKILL.md` has the whole behaviour). In short, for each store, found on every run (the vault at `~/mnemonic-vault` and every worktree of `/repos/memory.git`):

- A store behind its upstream is rebased in a throwaway worktree. On a conflict the rebase is aborted and the store is left as it was.
- A store ahead of its upstream is pushed, never forced.
- A detached HEAD or a branch with no upstream is skipped and reported. Today the archived handoff worktree `/workspace/workspaces/archive/toolchain-workspaces-memory` is one.
- Uncommitted and staged files are never committed or stashed. Their number is in each store's line.

It prints one line per store and a total, and fails when any store failed. A failed run notifies ntfy, and Dagu's failure triage sees it as it does any failed DAG.

## Run it by hand

```sh
dagu start memory-push -- DRY_RUN=1   # fetch and report; rebase and push nothing
dagu start memory-push                # push now
```

## When it fails

A failed night is retried the next night and every night after, so a store that stays failed (a rebase conflict, an uncommitted file that collides with an incoming change, a merge commit, no push permission) keeps the run red until someone fixes it. The failure notifies ntfy and Dagu's failure triage. The run's log has one line per store saying why; "Reading a run" in `/workflows/main/skills/memory-push/SKILL.md` has the fix for each.

## What it needs

- Push access for `wyrd-automation[bot]`, which every unattended git command here runs as, to `wyrd-company/memory`. A failure on every store with a permission error is that grant missing.
- The Wyrwood vault socket, for the bot's token.

## Test

```sh
tests/memory-push/dag.sh                    # this DAG, with a stand-in for the script
/workflows/main/tests/memory-push/push.sh   # the script, against temporary repositories
```
