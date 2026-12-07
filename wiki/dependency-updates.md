# Dependency updates

Automated Renovate reviews are disabled in this workspace. The `dependency-updates.yml` settings file is deliberately absent, so the shared workflow queues no reviews and removes its Trowel hook.

To enable reviews again, restore the settings file through a GitPR against `workspace/airlock`, following [the setup guide](/workflows/main/skills/dependency-updates/references/setup.md). The former repository configuration is available in Git history.

The shared workflow and agent instructions are described in `/workflows/main/README.md` and `/workflows/main/skills/dependency-updates/SKILL.md`. Review state is stored under `~/.local/state/dependency-updates/repos/`.
