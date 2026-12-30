# dependency-updates

The shared `standard-dependency-updates` DAG and Trowel's `workflow_run.completed` events start a review thread for each Renovate pull request in the repositories listed in `dependency-updates.yml`, once its checks finish. Each repository's threads open in its own T3 project, titled `Renovate: <owner/repo>#<number> at <head> (<attempt>)`, one at a time; reviewers and fixers commit as their agents' bots via the workflow's Kynes token, and contact `boblangley` when a decision is needed.

- How it works: `/workflows/main/README.md`, section Dependency updates
- What the agents follow: `/workflows/main/skills/dependency-updates/SKILL.md`
- Setup guide: `/workflows/main/skills/dependency-updates/references/setup.md`
- Trowel snippet: `/etc/trowel/conf.d/50-dependency-updates.yml`, rewritten by each daily run
- State: `~/.local/state/dependency-updates/repos/<owner>__<repo>.json`
- Review one repository now: `dagu enqueue --config /etc/dagu/config.yml --params-stdin /workflows/main/sub-dags/dependency-updates-handle.yml <<<'{"REPO": "<owner/repo>"}'`

## Repositories

- `wyrd-company/theairlock.app` (T3 project `/workspace/airlock/theairlock.app`): reviewed.
- `wyrd-company/airlock`: deliberately paused. It has a `renovate.json`, but the operator chose to start with one repository. Recorded in `/workspace/AGENTS.md`. Add it once the first reviews look right.

Reviews were disabled on 2026-12-07 and re-enabled for `theairlock.app` on 2026-12-24 at the operator's request.
