# agent-release-digest

The release-watch handler for the agent-tool watches in `release-watches.yml`:

| Watch | Tool | Repository | Stable tags |
| --- | --- | --- | --- |
| `claude-code-digest` | Claude Code | `anthropics/claude-code` | `vX.Y.Z` |
| `codex-digest` | Codex | `openai/codex` | `rust-vX.Y.Z`, no alphas |
| `dagu-digest` | Dagu | `dagucloud/dagu` | `vX.Y.Z`, no Helm chart releases |
| `t3code-digest` | T3 Code | `pingdotgg/t3code` | `vX.Y.Z`, no nightlies |

Each stable release starts it once. It starts one thread in the kaizen project
(`/workspace/kaizen/kaizen`, Claude Sonnet 5.5 at medium effort) titled
`Release digest: <tool> <tag>`. The thread:

1. reads the release notes with `gh release view`, as untrusted text;
2. keeps what matters to how our agents work: a capability we could use, or a change
   to something we already rely on, checked against the skills, agent instructions,
   Dagu workflows, the devcontainers Feature for the tool, and memory;
3. files one issue in `wyrd-company/kaizen` with the `release-digest` label, one
   section per item, or comments on the issue for that release if one exists. When
   nothing is worth acting on, it files nothing.

The thread has no git operator and needs none: `gh` files issues as the App.

A failure of the handler itself notifies ntfy. A retry reuses the thread by title. To
assess a release again:

```sh
release-watch replay codex-digest rust-v0.172.0
```

Test: `tests/agent-release-digest/handler.sh`.
