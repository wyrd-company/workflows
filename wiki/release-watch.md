# release-watch

The shared `standard-release-watch` DAG polls the GitHub feeds listed in `release-watches.yml` every 15 minutes and starts each watch's handler DAG once per new matching release or tag. Trowel routes webhook-sourced watches through `/etc/trowel/conf.d/50-release-watch.yml`, which each poll updates.

- Shared parts and how to add a watch: `/workflows/main/skills/release-watch/SKILL.md`
- State: `~/.local/state/release-watch/<watch>.json` (what each watch has seen and delivered)
- Check the watch list: `release-watch check`
- What would run now: `release-watch poll --dry-run`
- Run a handler again: `release-watch replay <watch> <tag>`

## Watches

| Watch | Repository | Handler | Why |
| --- | --- | --- | --- |
| `t3code-stable` | `pingdotgg/t3code` (feed and latest, stable tags) | [t3code-release](t3code-release.md) | Each stable T3 Code release needs a t3code-client update and release |
| `kiroshi-t3code-stable` | `wyrd-company/t3code-client` (webhook and feed, `t3code-lib@X.Y.Z` tags) | [kiroshi-release](kiroshi-release.md) | After t3code-client publishes a new `@wyrd-company/t3code-lib` for a newer stable T3 Code release, Kiroshi refreshes its release input, bumps `t3code-lib`, and releases |
