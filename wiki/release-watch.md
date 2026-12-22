# release-watch

The shared `standard-release-watch` DAG polls the GitHub feeds listed in
`release-watches.yml` every 15 minutes and starts each watch's handler DAG
once per new matching release or tag. Trowel routes webhook-sourced watches
through `/etc/trowel/conf.d/50-release-watch.yml`, which each poll updates.

- Shared parts and how to add a watch: `/workflows/main/skills/release-watch/SKILL.md`
- State: `~/.local/state/release-watch/<watch>.json` (what each watch has seen and delivered)
- Check the watch list: `release-watch check`
- What would run now: `release-watch poll --dry-run`
- Run a handler again: `release-watch replay <watch> <tag>`

## Watches

| Watch | Repository | Handler | Why |
| --- | --- | --- | --- |
| `t3code-stable` | `pingdotgg/t3code` (feed, stable tags) | [t3code-release](t3code-release.md) | A T3 Code release can break the t3code-server feature at startup |
| `claude-code-digest` | `anthropics/claude-code` (feed, stable tags) | [agent-release-digest](agent-release-digest.md) | Find what a Claude Code release changes for how our agents work |
| `codex-digest` | `openai/codex` (feed, stable tags) | [agent-release-digest](agent-release-digest.md) | Find what a Codex release changes for how our agents work |
| `dagu-digest` | `dagucloud/dagu` (feed, stable tags) | [agent-release-digest](agent-release-digest.md) | Find what a Dagu release changes for how our agents work |
| `t3code-digest` | `pingdotgg/t3code` (feed, stable tags) | [agent-release-digest](agent-release-digest.md) | Find what a T3 Code release changes for how our agents work |
| `gh-pr-artifact-digest` | `github/gh-pr-artifact` (feed, stable tags) | [agent-release-digest](agent-release-digest.md) | Track breaking CLI or preview API changes in `gh-pr-artifact` |
