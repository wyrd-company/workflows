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
   starts with the release's marker line, `<!-- release-digest: <repo>@<tag> -->`;
3. starts one thread in the kaizen project (`/workspace/kaizen/kaizen`, Claude Sonnet
   5.5 at medium effort) titled `Release digest: <tool> <tag>`, given the notes file,
   the marker and the issue it found;
4. waits up to an hour for the thread to finish, and checks its last line against
   what Kaizen now holds: `DIGEST: nothing` with no new marked issue;
   `DIGEST: filed <url>` when there was none before and `<url>` is now the one marked
   issue; `DIGEST: commented <url>` for a comment, made since the thread started, on
   the issue found in step 2.

The thread reads the notes as untrusted text and keeps what matters to how our agents
work: a capability we could use, or a change to something we already rely on, checked
against the skills, agent instructions, Dagu workflows, the devcontainers Features and
memory. It files one issue with the label and marker, one section per item, or
comments on the issue the handler found. When nothing is worth acting on, it files
nothing. It has no git operator and needs none.

The run fails, and the handler notifies ntfy, when the notes fetch or issue lookup
fails, two issues carry one release's marker (remove the marker line from the wrong
one, then replay), the thread does not start, ends failed, is still going after an
hour, or ends with a `DIGEST` line that is missing or does not match Kaizen. Only the first three happen before a thread starts.

## Trust

The thread runs with the same shell and GitHub App as any workspace thread; only its
instructions keep it to one issue or comment. We accept that for these four
publishers because we already install and run their tools with that access: their
release notes are no riskier than their code. Do not point this handler at a
repository we do not already run.

## Catch-up

A poll every 15 minutes sees every stable release. When the feed has moved past
everything the watch saw, the poll reads one page of the API: the 100 newest releases
of any kind. So the limit is a count, not a time: with more than 100 releases since
the last poll, the older ones are not checked. For Codex, which publishes a few alphas
a day, that is about a month; for the other three it is longer. The poll then
notifies `release-watch gap: <watch>`.

After that alert, go down the repository's releases page from the newest stable
release and replay each one that has no `Release digest: <tool> <tag>` thread in the
kaizen project. Stop at the release before the alert's gap began. Every assessed
release has a thread, whether or not it filed an issue, and the poll that raised the
alert assesses only the newest, so a newer thread does not mean the older ones were
assessed.

## Running it again

The thread is reused by title, so a replay while `Release digest: <tool> <tag>` is
open sends it nothing new: it checks that thread's outcome again. To assess a release again, message that
thread, or archive it and replay:

```sh
release-watch replay codex-digest rust-v0.172.0
```

Test: `tests/agent-release-digest/handler.sh`.
