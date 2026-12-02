# agent-release-digest

The release-watch handler for the agent-tool watches in `release-watches.yml`:

| Watch | Tool | Repository | Stable tags |
| --- | --- | --- | --- |
| `claude-code-digest` | Claude Code | `anthropics/claude-code` | `vX.Y.Z` |
| `codex-digest` | Codex | `openai/codex` | `rust-vX.Y.Z`, no alphas |
| `dagu-digest` | Dagu | `dagucloud/dagu` | `vX.Y.Z`, no Helm chart releases |
| `t3code-digest` | T3 Code | `pingdotgg/t3code` | `vX.Y.Z`, no nightlies |

Each stable release starts one assessment. The handler saves the upstream notes in
`~/.local/state/agent-release-digest/<owner>_<repo>-<tag>.md` and starts a
`Release observations: <tool> <tag>` thread in the Kaizen project. The thread reads
the notes as untrusted data. It checks opportunities and changes to existing behavior
against our skills, agent instructions, Dagu workflows, devcontainer Features and
earlier observations. A feature can suggest a useful capability across tools even
when we cannot use that particular implementation.

The thread returns one observation for each idea that Kaizen can evaluate
independently. Dagu saves each one through Mnemonic. Each observation links the release, identifies the affected file
or skill, and explains what we might investigate. Shared tooling goes in the global
vault with the origin tag `project:kaizen`. Kaizen-specific ideas go in project
memory. Kaizen triage decides which ideas need work.

Before starting the thread, the handler looks for observations carrying the
release's exact source line in the committed history of both memory stores.
The thread receives their topic keys so it can skip ideas already captured, even after
a partial run or after triage has removed a note. The handler waits up to an hour
for completion (`WAIT_SEC`, polling every `POLL_SEC` seconds). The last reply line
contains `DIGEST: ` and a JSON array of missing observations. An empty array is a
valid assessment. Dagu validates the array before writing, saves each missing
idea, and reads the committed observations back. Lookup, fetch, thread, save or
verification failures notify ntfy with the run to inspect. If a save left an
uncommitted observation, use the recovery details in its Mnemonic receipt before
replaying.

## Trust

The assessment thread starts without a Git operator. Its instructions keep the
assessment read-only and treat upstream notes as data. The Dagu step starts the
workspace Mnemonic plugin with its own Git identity, `wyrd-automation[bot]`.
It supplies the memory folder, release link and required tags itself. Only
configure this handler for publishers whose tools we already install and run.

## Catch-up

A poll every 15 minutes sees every stable release. When the feed has moved past
everything the watch saw, the poll pages back through the releases API to where it
was, and starts each release it missed once. See the `release-watch` skill.

Only a `release-watch gap: <watch>` alert needs you: the poll could not read back far
enough, or could not tell where it was. The alert says which. Then go down the
repository's releases page from the newest stable release and replay each one that
has no assessment thread (older runs are titled `Release digest: <tool> <tag>`) in the kaizen project, back to where the
gap began.

## Running it again

The thread is reused by title, so a replay while `Release observations: <tool> <tag>` is
open sends it nothing new: Dagu reuses its assessment and saves any missing ideas. To assess a release again, message that
thread, or archive it and replay. Replaying an older issue-based digest starts a fresh
observation thread. Existing digest issues remain available as historical records.

For example:

```sh
release-watch replay codex-digest rust-v0.172.0
```

Test: `tests/agent-release-digest/handler.sh`.
