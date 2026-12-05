# dependency-updates

The shared `standard-dependency-updates` DAG and Trowel's `workflow_run.completed` events start a review thread for each Renovate pull request in the repositories listed in `dependency-updates.yml`, once its checks finish. Each repository's threads open in its own T3 project, titled `Renovate: <owner/repo>#<number> at <head> (<attempt>)`, one at a time, and the workflow registers `boblangley` as each thread's git operator.

- How it works: `/workflows/main/README.md`, section Dependency updates
- What the agents follow: `/workflows/main/skills/dependency-updates/SKILL.md`
- Setting up and widening: `/workflows/main/skills/dependency-updates/references/setup.md`
- Trowel snippet: `/etc/trowel/conf.d/50-dependency-updates.yml`, rewritten by each daily run
- State: `~/.local/state/dependency-updates/repos/<owner>__<repo>.json`
- Review one repository now: `dagu enqueue --config /etc/dagu/config.yml --params-stdin /workflows/main/sub-dags/dependency-updates-handle.yml <<<'{"REPO": "<owner/repo>"}'`

## Repositories

Started with `toha`, `deck` and `trowel`, each with Renovate pull requests open when listed. To widen, add a repository to `dependency-updates.yml` once the first reviews look right (see [the setup steps](/workflows/main/skills/dependency-updates/references/setup.md) for what to check first).
