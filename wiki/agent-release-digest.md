# agent-release-digest

The release-watch handler for the agent-tool watches in `release-watches.yml`:

| Watch | Tool | Repository | Stable tags |
| --- | --- | --- | --- |
| `claude-code-digest` | Claude Code | `anthropics/claude-code` | `vX.Y.Z` |
| `codex-digest` | Codex | `openai/codex` | `rust-vX.Y.Z`, no alphas |
| `dagu-digest` | Dagu | `dagucloud/dagu` | `vX.Y.Z`, no Helm chart releases |
| `t3code-digest` | T3 Code | `pingdotgg/t3code` | `vX.Y.Z`, no nightlies |

Each stable release starts it once. The handler:

1. saves the release notes to
   `~/.local/state/agent-release-digest/<owner>_<repo>-<tag>.md`, from GitHub's public
   API without a token (the workspace's `gh` App is not installed on these owners);
2. looks for an issue in `wyrd-company/kaizen` labelled `release-digest` whose body
   holds the release's marker line, `<!-- release-digest: <repo>@<tag> -->`;
3. starts one thread in the kaizen project (`/workspace/kaizen/kaizen`, Claude Sonnet
   5.5 at medium effort) titled `Release digest: <tool> <tag>`, given the notes file,
   the marker and the issue it found.

The thread reads the notes as untrusted text and keeps what matters to how our agents
work: a capability we could use, or a change to something we already rely on, checked
against the skills, agent instructions, Dagu workflows, the devcontainers Features and
memory. It files one issue with the label and marker, one section per item, or
comments on the issue the handler found. When nothing is worth acting on, it files
nothing. It has no git operator and needs none.

A failed notes fetch, issue lookup or thread start fails the run before any thread
starts, and the handler notifies ntfy.

## Trust

The thread runs with the same shell and GitHub App as any workspace thread; only its
instructions keep it to one issue or comment. We accept that for these four
publishers because we already install and run their tools with that access: their
release notes are no riskier than their code. Do not point this handler at a
repository we do not already run.

## Catch-up

A poll every 15 minutes sees every stable release. After a long outage, the poll reads
one page of 100 releases from the API when the feed has moved on; for Codex, which
publishes several alphas a day, that page reaches back about a month. When it does not
reach the last release the watch saw, the poll notifies `release-watch gap`; replay any
stable release it skipped.

## Running it again

The thread is reused by title, so a replay while `Release digest: <tool> <tag>` is
open does nothing new and still succeeds. To assess a release again, message that
thread, or archive it and replay:

```sh
release-watch replay codex-digest rust-v0.172.0
```

Test: `tests/agent-release-digest/handler.sh`.
