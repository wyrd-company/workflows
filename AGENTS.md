<main-worfklows-context path="/workflows/main">
This folder is the `main` checkout of the `workflows` repository.

Its purpose is to provide sub-dags, scripts, and skills for re-usable workflows/patterns.

`/workflows/main` is read-only in every workspace. When you are already in the repository project that owns `workflows` (`/workspace/<project>/workflows`), create a worktree branch from `origin/main` in that repository folder, complete the standard review cycle, and leave the merge to the operator. From any other workspace (or from `/workflows/local`), open a top-level thread in the workspace and T3 project that owns `workflows` instead of creating a worktree here (see the `executing` skill's `other-workspaces` reference).

```tree
.
├── bin/              # Re-usable scripts called by dags, on the Dagu PATH
│   └── workspace-standard # Install standard workflows and inspect their status
├── docs/             # Design documents: technical designs, decisions, spikes
├── prompts/          # Prompt templates rendered by workflow scripts
├── standard/         # Complete Dagu workflows for every workspace
├── sub-dags/         # Re-usable sub-dags
├── skills/           # Skills related to re-usable sub-dags/patterns here.
│   ├── references/   # Additional documentation for the skill for progressive discovery.
│   ├── scripts/      # Scripts to make the skill or template easier to use. As appropriate
│   ├── template/     # Toha template for the skill. As appropriate.
│   ├── SKILL.md      # The SKILL.md file
│   └── template.yml  # The Toha template config. As appropriate
├── template/         # Toha template to initilialize new workspace branches
└── tests/            # Tests here. Namespace them with the sub-dag e.g. `<sub-dag-file-name>/<test>.py|sh`
```

Sibling paths under `/workflows`:

```tree
../local/             # Local dags, scripts, tests, etc
../worktrees/local/   # Worktrees for changes to this workspace's local workflows branch
```

`bin/dagu-failure-triage` renders Jinja2 templates from `prompts/dagu-failure-triage/` under `/usr/bin/python3 -I` (Debian's `python3-jinja2`); see [README.md](README.md#dagu-failure-triage).
</main-workflows-context>
