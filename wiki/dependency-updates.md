# dependency-updates

The shared `standard-dependency-updates` DAG and Trowel's `workflow_run.completed` events start a review thread for each Renovate pull request in the repositories listed in `dependency-updates.yml`, once its checks finish. Each repository's threads open in its own T3 project, the repository's folder under `/workspace/workspaces`, titled `Renovate: <owner/repo>#<number> at <head> (<attempt>)`, one at a time, and the workflow registers `boblangley` as each thread's git operator.

- How it works: `/workflows/main/README.md`, section Dependency updates
- What the agents follow: `/workflows/main/skills/dependency-updates/SKILL.md`
- Trowel snippet: `/etc/trowel/conf.d/50-dependency-updates.yml`, rewritten by each daily run
- State: `~/.local/state/dependency-updates/repos/<owner>__<repo>.json` (the head each pull request was last reviewed at, and its thread)
- Review one repository now: `dagu enqueue --config /etc/dagu/config.yml --params-stdin /workflows/main/sub-dags/dependency-updates-handle.yml <<<'{"REPO": "<owner/repo>"}'`

## Repositories

Started with three of the workspaces repositories, against a backlog of over 200 open Renovate pull requests across the organisation, then widened to agent-marketplace, workspace-ansible, workspace-dotfiles and workspace-template. rig.wyrd.team is left out on purpose while it is in development, and the azure-key-vault-github-app-token repository has moved to the toolchain workspace.
