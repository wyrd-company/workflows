#!/usr/bin/env bash
# Runs dags/t3code-release.yml in a scratch Dagu, with the shared sub-DAGs and scripts
# of workflows main, its t3 test stub and a notify-send stub of its own (stubs/), against
# a scratch t3code-client project whose package.json pins T3 Code 0.1.13. Checks that a
# newer release starts the planning thread, instructs top-level handoff and settle,
# notifies once, and waits for completion; that a reused thread skips duplicate
# notifications; that a failed thread fails the run and alerts; that the pinned or an
# older release does nothing; and that a missing pin or watch param fails and notifies.
# Usage: tests/t3code-release/handler.sh   (WORKFLOWS_MAIN=<main checkout> [/workflows/main])
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
main="${WORKFLOWS_MAIN:-/workflows/main}"
scratch="$(mktemp -d /tmp/agent.XXXXXXXX)"
trap 'rm -rf "$scratch"' EXIT

failures=0 checks=0
check() { # check DESCRIPTION COMMAND...
    local what=$1; shift
    checks=$((checks + 1))
    if "$@" >/dev/null 2>&1; then echo "ok   $case_name: $what"; else echo "FAIL $case_name: $what" >&2; failures=$((failures + 1)); fi
}

# [PIN=VERSION] [PRECREATE=1] [STUB_T3_STATUS=STATUS] run NAME TAG [PARAM=VALUE...]: one handler run
run() {
    case_name=$1
    local tag=$2; shift 2
    local dir="$scratch/$case_name"
    local -x DAGU_HOME="$dir/dagu"
    stub="$dir/stub" project="$dir/t3code-client"
    mkdir -p "$stub" "$project/main/packages/t3code-lib"
    # PIN= runs with no package.json
    [ -z "${PIN-0.1.13}" ] || echo "{\"devDependencies\": {\"t3\": \"${PIN-0.1.13}\"}}" >"$project/main/packages/t3code-lib/package.json"
    if [ "${PRECREATE:-0}" = "1" ]; then
        jq -n --arg title "Plan and release t3code-client for T3 Code $tag" \
            '[{threadId: "thread-existing", title: $title, status: "completed", archived: false, settledAt: null}]' \
            >"$stub/threads.json"
    fi
    cat >"$dir/base.yml" <<EOB
env:
  - STUB_STATE: $stub
  - STUB_T3_STATUS: ${STUB_T3_STATUS:-completed}
  - NTFY_TOPIC: sample-topic
  - XDG_STATE_HOME: $dir/xdg
  - PATH: $root/tests/t3code-release/stubs:$main/tests/reactions/stubs:$main/bin:${PATH}
EOB
    cat >"$dir/config.yml" <<EOB
skip_examples: true
paths:
  base_config: $dir/base.yml
  dags_dir: $root/dags
  alt_dags_dir: $main/sub-dags
  data_dir: $dir/data
  log_dir: $dir/logs
EOB
    # Dagu defaults its event store from DAGU_HOME, independently of log_dir.
    event_store=$(dagu config --config "$dir/config.yml" --values --format json |
        jq -er '.[] | select(.key == "paths.event_store_dir") | .value')
    if [[ "$event_store" != "$DAGU_HOME/logs/admin/events" ]]; then
        echo "Refusing to run test DAG: event store is outside the test Dagu home: $event_store" >&2
        exit 1
    fi
    (cd "$dir" && dagu start --config "$dir/config.yml" "$root/dags/t3code-release.yml" -- \
        WATCH=t3code-stable TAG="$tag" VERSION="${tag#v}" \
        URL="https://github.com/pingdotgg/t3code/releases/tag/$tag" \
        PROJECT="$project" OPERATOR_SOURCE=source-thread WAIT_SEC=30 POLL_SEC=1 "$@" >/dev/null 2>&1) || true
    status=$(dagu status --config "$dir/config.yml" "$root/dags/t3code-release.yml" 2>/dev/null)
}
step() { grep -Eq "$1 .*\\[$2\\]|$1 \\[$2\\]" <<<"$status"; }

run newer v0.1.14
check "starts the planning thread" step plan succeeded
check "in the t3code-client project, on Claude Opus 5.5 at high effort" \
    grep -q -- "--provider claudeAgent --model claude-opus-5-5 --option effort=high $project -" "$stub/start.argv"
check "titled for the release" grep -q -- '--title Plan and release t3code-client for T3 Code v0.1.14' "$stub/start.argv"
check "copying the operator from the source thread" grep -q 'git operator set --from source-thread' "$stub/start.message"
check "naming the pinned version" grep -q 'pins T3 Code 0.1.13' "$stub/start.message"
check "and covering every release since it" grep -q 'cover every stable release after 0.1.13 up to v0.1.14' "$stub/start.message"
check "handing off to a top-level thread via t3_thread_launch without delegate_task" \
    grep -Fq 'using `t3_thread_launch` (not `delegate_task`, and without `notifyOnCompletion`), targeting Codex `gpt-6.2-sol` at `reasoningEffort` high' "$stub/start.message"
check "and settling itself via t3_thread_organize" grep -Fq 'settle this thread with `t3_thread_organize` (`action: "settle"`)' "$stub/start.message"
check "and leaving no unexpanded template variables" bash -c '! grep -q "\${" "$1"' _ "$stub/start.message"
check "and the run that started it" grep -Eq 'Started by Dagu run t3code-release/[0-9a-f-]+' "$stub/start.message"
check "and notifies with the thread" grep -q -- '--url https://t3/thread-0' "$stub/notify.log"
check "and waits for the planning thread to finish" step done succeeded

PRECREATE=1 run reused v0.1.14
check "succeeds when reusing an existing thread" grep -q 'Result: Succeeded' <<<"$status"
check "reuses the thread without starting a new one" test ! -e "$stub/start.argv"
check "skips duplicate start notification" step tell skipped
check "writes no notification on reuse" test ! -e "$stub/notify.log"
check "still waits for the reused thread" step done succeeded

STUB_T3_STATUS=failed run failed-thread v0.1.14
check "sends the start notification before waiting" grep -q -- '--url https://t3/thread-0' "$stub/notify.log"
check "fails the wait step" step done failed
check "fails the DAG run" grep -q 'Result: Failed' <<<"$status"
check "alerts through handler_on.failure" grep -Fq 't3code-release failed for v0.1.14' "$stub/notify.log"

for tag in v0.1.13 v0.1.12; do
    run "not-newer-$tag" "$tag"
    check "succeeds" grep -q 'Result: Succeeded' <<<"$status"
    check "does not plan" step plan skipped
    check "starts no thread" test ! -e "$stub/start.argv"
    check "does not notify" test ! -e "$stub/notify.log"
done

PIN= run no-pin v0.1.14
check "a missing pin fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 't3code-release failed for v0.1.14' "$stub/notify.log"

run no-operator-source v0.1.14 OPERATOR_SOURCE=
check "an empty operator source fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "records the expected failure in the test event store" jq -es \
    'any(.[]; .dag_name == "t3code-release" and .type == "dag.run.failed")' "$event_store"/inbox/*.json

echo "$checks checks, $failures failed"
[ "$failures" -eq 0 ]
