# dependency-updates

The shared `standard-dependency-updates` DAG and Trowel's `workflow_run.completed` events start a review thread for each Renovate pull request in the repositories listed in `dependency-updates.yml`, once its checks finish. Each repository's threads open in its own T3 project, and the workflow registers `boblangley` as each thread's git operator.

- How it works: `/workflows/main/README.md`, section Dependency updates
- What the agents follow: `/workflows/main/skills/dependency-updates/SKILL.md`
- Setting up and widening: `/workflows/main/skills/dependency-updates/references/setup.md`

## Repositories

Started with `telepathy`, `akashic-garden` and `bandersnatch`, which have Renovate configured. `mealshire.com` is also set up here but is reviewed by the `websites` workspace, so it is not listed; it is due to migrate. `bandersnatch.ing`, `bandersnatch-extension` and `hero-budget.com` also run Renovate and can be added once the first reviews look right.
