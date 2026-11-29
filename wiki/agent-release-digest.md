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
   the marker and the issue it found.

The thread reads the notes as untrusted text and keeps what matters to how our agents
work: a capability we could use, or a change to something we already rely on, checked
against the skills, agent instructions, Dagu workflows, the devcontainers Features and
memory. It files one issue with the label and marker, one section per item, or
comments on the issue the handler found. Two issues with one release's marker fail the
run: close or edit one, then replay. When nothing is worth acting on, it files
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

A poll every 15 minutes sees every stable release. When the feed has moved past
everything the watch saw, the poll reads one page of the API: the 100 newest releases
of any kind. So the limit is a count, not a time: more than 100 releases since the
last poll and the older ones are not checked. For Codex, which publishes a few alphas
a day, 100 releases is about a month; for the other three it is longer. When the page
does not reach back to a release the watch saw, the poll notifies
`release-watch gap: <watch>`.

To find the stable releases a watch skipped, page back through the upstream releases,
newest first, until one the watch's state has seen or delivered: that is where the gap
starts. This is Codex; use the watch's repository and tag pattern:

```bash
bash -euo pipefail <<'EOF'
watch=codex-digest repo=openai/codex pattern='^rust-v[0-9]+\.[0-9]+\.[0-9]+$'
state=~/.local/state/release-watch/$watch.json
page=1
while :; do
  tags=$(curl -fsS --retry 3 "https://api.github.com/repos/$repo/releases?per_page=30&page=$page" |
    jq -r '.[] | "\(.tag_name) \(.prerelease)"')
  [ -n "$tags" ] || break
  while read -r tag pre; do
    jq -e --arg t "$tag" '(.seen + (.delivered | keys)) | index($t)' "$state" >/dev/null && break 2
    if [ "$pre" = false ] && grep -Eq "$pattern" <<<"$tag"; then echo "$tag"; fi
  done <<<"$tags"
  page=$((page + 1))
done
EOF
```

A failed request stops it with an error rather than an empty list. Pages are 30
releases, because 100 Codex releases with their notes can time out.

Then `release-watch replay <watch> <tag>` for each one to assess.

## Running it again

The thread is reused by title, so a replay while `Release digest: <tool> <tag>` is
open does nothing new and still succeeds. To assess a release again, message that
thread, or archive it and replay:

```sh
release-watch replay codex-digest rust-v0.172.0
```

Test: `tests/agent-release-digest/handler.sh`.
