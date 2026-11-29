#!/usr/bin/env bash
# Runs dags/t3code-release.yml in a scratch Dagu for each workflow conclusion, with
# the shared sub-DAGs and scripts of workflows main, its test stubs for gh and t3,
# and a notify-send stub of its own (stubs/). Checks that anything but success starts the investigation thread and
# notifies, success does neither, and a failed dispatch notifies through the handler.
# Then that the run waits for the investigation, and notifies through the handler when
# it ends failed or is still going at the deadline.
# Usage: tests/t3code-release/handler.sh   (WORKFLOWS_MAIN=<main checkout> [/workflows/main])
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
main="${WORKFLOWS_MAIN:-/workflows/main}"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT

failures=0 checks=0
check() { # check DESCRIPTION COMMAND...
    local what=$1; shift
    checks=$((checks + 1))
    if "$@" >/dev/null 2>&1; then echo "ok   $case_name: $what"; else echo "FAIL $case_name: $what" >&2; failures=$((failures + 1)); fi
}

# run CONCLUSION [DISPATCH_FAIL] [ENV_LINES]: one handler run, leaving its step states
# in status. CASE names the case [CONCLUSION]; WAIT_SEC sets the wait for the thread [60].
run() {
    case_name=${CASE:-$1}
    local dir="$scratch/$case_name"
    stub="$dir/stub"
    mkdir -p "$stub"
    cat >"$dir/base.yml" <<EOF
env:
  - STUB_STATE: $stub
  - STUB_GH_CONCLUSION: $1
  - STUB_GH_DISPATCH_FAIL: "${2:-}"
  - GH_WORKFLOW_RUN_INTERVAL: "0"
  - NTFY_TOPIC: sample-topic
  - XDG_STATE_HOME: $dir/xdg
  - PATH: $root/tests/t3code-release/stubs:$main/tests/reactions/stubs:$main/bin:${PATH}
${3:-}
EOF
    cat >"$dir/config.yml" <<EOF
skip_examples: true
paths:
  base_config: $dir/base.yml
  dags_dir: $root/dags
  alt_dags_dir: $main/sub-dags
  data_dir: $dir/data
  log_dir: $dir/logs
EOF
    (cd "$dir" && dagu start --config "$dir/config.yml" "$root/dags/t3code-release.yml" -- \
        TAG=v0.1.14 VERSION=0.1.14 URL=https://github.com/pingdotgg/t3code/releases/tag/v0.1.14 \
        WAIT_SEC="${WAIT_SEC:-60}" POLL_SEC=0.2 >/dev/null 2>&1) || true
    status=$(dagu status --config "$dir/config.yml" "$root/dags/t3code-release.yml" 2>/dev/null)
}
step() { grep -Eq "$1 .*\\[$2\\]|$1 \\[$2\\]" <<<"$status"; }

run success
check "dispatches the version" grep -q 'stdin {"version": "0.1.14"}' "$stub/gh.log"
check "does not investigate" step investigate skipped
check "does not notify" test ! -e "$stub/notify.log"
check "does not wait" step done skipped

for conclusion in failure cancelled timed_out neutral skipped; do
    run "$conclusion"
    check "starts the investigation thread" step investigate succeeded
    check "in the devcontainers project, on gpt-6.1-terra at high effort" \
        grep -q -- '--provider codex --model gpt-6.1-terra --option reasoningEffort=high /workspace/workspaces/devcontainers -' "$stub/start.argv"
    check "naming the release and the run" grep -q 'actions/runs/42 (conclusion: '"$conclusion"')' "$stub/start.message"
    check "and notifies with the thread" grep -q -- '--url https://t3/thread-0' "$stub/notify.log"
    check "waits for it to complete" step done succeeded
    check "and succeeds" grep -q 'Result: Succeeded' <<<"$status"
done

for ended in failed interrupted; do
    CASE=thread-$ended run failure "" "  - STUB_T3_STATUS: $ended"
    check "an investigation that ends $ended fails the run" grep -q 'Result: Failed' <<<"$status"
    check "and the handler notifies" grep -q 't3code-release failed for v0.1.14' "$stub/notify.log"
done

CASE=thread-stuck WAIT_SEC=1 run failure "" "  - STUB_T3_RUNNING_SHOWS: '1000000'"
check "an investigation still going at the deadline fails the run" grep -q 'Result: Failed' <<<"$status"
check "and the handler notifies" grep -q 't3code-release failed for v0.1.14' "$stub/notify.log"

run failure 1
check "a failed dispatch fails the run" grep -q 'Result: Failed' <<<"$status"
check "and the handler notifies" grep -q 't3code-release failed for v0.1.14' "$stub/notify.log"

echo "$checks checks, $failures failed"
[ "$failures" -eq 0 ]
