#!/usr/bin/env bash
# Runs dags/memory-push.yml in a scratch Dagu with the shared memory-push sub-DAG from
# workflows main, and stand-ins for the memory-push script and notify-send (stubs/).
# Checks that the schedule falls before kaizen-collect's, that a run calls the script
# once, and that a script that fails fails the run and notifies. The script itself is
# tested in workflows main: tests/memory-push/push.sh.
# Usage: tests/memory-push/dag.sh   (WORKFLOWS_MAIN=<main checkout> [/workflows/main])
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
main="${WORKFLOWS_MAIN:-/workflows/main}"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT

failures=0
check() { # check DESCRIPTION COMMAND...
    local what=$1; shift
    if "$@" >/dev/null 2>&1; then echo "ok   $case_name: $what"; else echo "FAIL $case_name: $what" >&2; failures=$((failures + 1)); fi
}

# minute_of FILE: the minutes after midnight UTC of a daily "M H * * *" schedule
minute_of() {
    local m h
    read -r m h _ < <(sed -n 's/^schedule: *"\(.*\)"/\1/p' "$1")
    echo $((h * 60 + m))
}

# run RC [PARAM...]: one run of the DAG, leaving the stub logs in $stub and the run's state in status
run() {
    case_name=rc$1${2:+-dry}
    local rc=$1; shift
    local dir="$scratch/$case_name"
    stub="$dir/stub"
    mkdir -p "$stub"
    cat >"$dir/base.yml" <<YML
env:
  - STUB_STATE: $stub
  - STUB_MEMORY_PUSH_RC: "$rc"
  - PATH: $root/tests/memory-push/stubs:${PATH}
YML
    cat >"$dir/config.yml" <<YML
skip_examples: true
paths:
  base_config: $dir/base.yml
  dags_dir: $root/dags
  alt_dags_dir: $main/sub-dags
  data_dir: $dir/data
  log_dir: $dir/logs
YML
    (cd "$dir" && dagu start --config "$dir/config.yml" "$root/dags/memory-push.yml" -- "$@" >/dev/null 2>&1) || true
    status=$(dagu status --config "$dir/config.yml" "$root/dags/memory-push.yml" 2>/dev/null)
}

case_name=schedule
check "runs nightly at 00:30 UTC" grep -Fxq 'schedule: "30 0 * * *"' "$root/dags/memory-push.yml"
check "finishes well before kaizen-collect starts" test "$(( $(minute_of "$root/dags/kaizen-collect.yml") - $(minute_of "$root/dags/memory-push.yml") ))" -ge 20
check "has a wiki page" test -s "$root/wiki/memory-push.md"

run 0
check "the run succeeds" grep -q '^Succeeded' <<<"$status"
check "calls the script once" test "$(wc -l <"$stub/memory-push.log")" -eq 1
check "not as a dry run: no argument, and an empty dry-run value" grep -Fxq 'memory-push  dry=' "$stub/memory-push.log"
check "no notification" test ! -e "$stub/notify.log"

run 0 DRY_RUN=1
check "a dry run reaches the script as the dry-run value" grep -Fxq 'memory-push  dry=1' "$stub/memory-push.log"

run 1
check "a failing script fails the run" grep -q '^Failed' <<<"$status"
check "and notifies" grep -Fq 'memory-push failed' "$stub/notify.log"

if [ "$failures" -gt 0 ]; then echo "$failures check(s) failed" >&2; exit 1; fi
echo "all checks passed"
