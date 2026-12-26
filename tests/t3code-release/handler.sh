#!/usr/bin/env bash
# Runs dags/t3code-release.yml in a scratch Dagu, with the shared sub-DAGs and scripts
# of workflows main, its t3 test stub and a notify-send stub of its own (stubs/), against
# a scratch t3code-client project whose package.json pins T3 Code 0.1.13. Checks that a
# newer release starts the planning thread, instructs operator registration before
# handoff, top-level handoff and settle, notifies once, waits and verifies the structured
# RESULT line; that missing/failed/incomplete handoff results fail and alert; that an
# open running or confirmed thread is reused without duplicate sends/notifications while
# a replay after a failed unsettled planner sends a resume turn; that a settled thread
# starts a new planner; that the pinned or an older release does nothing; and that a
# missing pin or watch param fails and notifies.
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

default_reply='Handed off.
RESULT: {"status":"handed_off","orchestrator_thread_id":"thread-orch-1"}'

# [PIN=VERSION] [PRECREATE=open|settled] [STUB_T3_STATUS=STATUS] [STUB_T3_RUNNING_SHOWS=N]
# [STUB_T3_PENDING=N] [REPLY=TEXT] [REUSE_DIR=NAME] run NAME TAG [PARAM=VALUE...]
run() {
    case_name=$1
    local tag=$2; shift 2
    local dir="$scratch/${REUSE_DIR:-$case_name}"
    local -x DAGU_HOME="$dir/dagu"
    stub="$dir/stub" project="$dir/t3code-client"
    mkdir -p "$stub" "$project/main/packages/t3code-lib"
    # PIN= runs with no package.json
    [ -z "${PIN-0.1.13}" ] || echo "{\"devDependencies\": {\"t3\": \"${PIN-0.1.13}\"}}" >"$project/main/packages/t3code-lib/package.json"
    if [ "${PRECREATE:-}" = "open" ]; then
        jq -n --arg title "Plan and release t3code-client for T3 Code $tag" \
            '[{threadId: "thread-existing", title: $title, status: "completed", archived: false, settled: false}]' \
            >"$stub/threads.json"
    elif [ "${PRECREATE:-}" = "settled" ]; then
        jq -n --arg title "Plan and release t3code-client for T3 Code $tag" \
            '[{threadId: "thread-settled", title: $title, status: "completed", archived: false, settled: true}]' \
            >"$stub/threads.json"
    fi
    printf '%s\n' "${REPLY-$default_reply}" >"$stub/reply.txt"
    cat >"$dir/base.yml" <<EOB
env:
  - STUB_STATE: $stub
  - STUB_T3_STATUS: ${STUB_T3_STATUS:-completed}
  - STUB_T3_RUNNING_SHOWS: ${STUB_T3_RUNNING_SHOWS:-0}
  - STUB_T3_PENDING: ${STUB_T3_PENDING:-0}
  - STUB_T3_REPLY_FILE: $stub/reply.txt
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
check "registering and confirming operator before commit, push, or handoff" \
    grep -Fq 'run `git operator set --from source-thread` and confirm `git operator` prints the operator handle first — before any commit, push, or `t3_thread_launch` handoff' "$stub/start.message"
check "naming the pinned version" grep -q 'pins T3 Code 0.1.13' "$stub/start.message"
check "and covering every release since it" grep -q 'cover every stable release after 0.1.13 up to v0.1.14' "$stub/start.message"
check "resuming handoff when a planned epic lacks an orchestrator" \
    grep -Fq 'planned epic exists for v0.1.14 but its orchestrator was never launched' "$stub/start.message"
check "handing off to a top-level thread via t3_thread_launch without delegate_task" \
    grep -Fq 'using `t3_thread_launch` (not `delegate_task`, and without `notifyOnCompletion`), targeting Codex `gpt-6.2-sol` at `reasoningEffort` high' "$stub/start.message"
check "and settling itself via t3_thread_organize" grep -Fq 'settle this thread with `t3_thread_organize` (`action: "settle"`)' "$stub/start.message"
check "and requiring a structured RESULT line" grep -Fq 'RESULT: {"status":"handed_off","orchestrator_thread_id":"<id>"}' "$stub/start.message"
check "and leaving no unexpanded template variables" bash -c '! grep -q "\${" "$1"' _ "$stub/start.message"
check "and the run that started it" grep -Eq 'Started by Dagu run t3code-release/[0-9a-f-]+' "$stub/start.message"
check "and notifies with the thread" grep -q -- '--url https://t3/thread-0' "$stub/notify.log"
check "and waits for the planning thread to finish" step done succeeded
check "and verifies the handoff result" step verify succeeded

REPLY='Already orchestrated.
RESULT: {"status":"skipped","reason":"epic already orchestrated in thread-orch-0"}' run skipped-result v0.1.14
check "accepts a verified skipped result" grep -q 'Result: Succeeded' <<<"$status"
check "passes verify on skipped result" step verify succeeded

REPLY='Could not launch the orchestrator.' run missing-result v0.1.14
check "fails when planner completes without a RESULT line" grep -q 'Result: Failed' <<<"$status"
check "fails the wait step on missing RESULT" step done failed
check "alerts on missing RESULT" grep -Fq 't3code-release failed for v0.1.14' "$stub/notify.log"

REPLY='Launch blocked.
RESULT: {"status":"failed","reason":"t3_thread_launch failed"}' run failed-result v0.1.14
check "fails when planner reports status failed" grep -q 'Result: Failed' <<<"$status"
check "fails the wait step on failed RESULT" step done failed
check "alerts on failed RESULT" grep -Fq 't3code-release failed for v0.1.14' "$stub/notify.log"

REPLY='Handed off.
RESULT: {"status":"handed_off"}' run missing-orch-id v0.1.14
check "fails when handed_off omits orchestrator_thread_id" grep -q 'Result: Failed' <<<"$status"
check "fails verify when orchestrator_thread_id is missing" step verify failed
check "alerts when orchestrator_thread_id is missing" grep -Fq 't3code-release failed for v0.1.14' "$stub/notify.log"

PRECREATE=open run reused v0.1.14
check "succeeds when reusing an open confirmed thread" grep -q 'Result: Succeeded' <<<"$status"
check "reuses the thread without starting a new one" test ! -e "$stub/start.argv"
check "skips duplicate start notification" step tell skipped
check "writes no notification on reuse" test ! -e "$stub/notify.log"
check "does not send a duplicate turn to a confirmed planner" test ! -e "$stub/send.message"
check "still waits and verifies the reused thread" step verify succeeded

PRECREATE=open STUB_T3_RUNNING_SHOWS=1 run reused-running v0.1.14
check "succeeds when reusing a still-running planner" grep -q 'Result: Succeeded' <<<"$status"
check "skips duplicate start notification for running planner" step tell skipped
check "does not send a duplicate turn to a running planner" test ! -e "$stub/send.message"
check "waits until running planner finishes and verifies" step verify succeeded

for active_status in preparing queued starting; do
    PRECREATE=open STUB_T3_STATUS="$active_status" run "reused-$active_status" v0.1.14 WAIT_SEC=1
    check "does not send a duplicate turn while planner is $active_status" test ! -e "$stub/send.message"
    check "skips duplicate start notification while planner is $active_status" step tell skipped
done

PRECREATE=open STUB_T3_PENDING=1 run reused-pending-request v0.1.14
check "fails when reused thread waits on a pending request" grep -q 'Result: Failed' <<<"$status"
check "does not answer pending request with a resume message" test ! -e "$stub/send.message"

# Replay against the same isolated state after a failed unsettled planner sends a self-contained resume turn
REPLY='Launch blocked.
RESULT: {"status":"failed","reason":"t3_thread_launch failed"}' run replay-failed-1 v0.1.14
check "first run fails on failed planner RESULT" grep -q 'Result: Failed' <<<"$status"
check "first run recorded one start and no send" bash -c 'grep -qx "start thread-0" "$1" && ! grep -q "^send " "$1"' _ "$stub/events.log"
REUSE_DIR=replay-failed-1 REPLY='Launch blocked.
RESULT: {"status":"failed","reason":"t3_thread_launch failed"}' run replay-failed-2 v0.1.14
check "replay reuses the open planner without starting a duplicate" bash -c '[ "$(grep -c "^start " "$1")" -eq 1 ]' _ "$stub/events.log"
check "replay skips duplicate start notification" step tell skipped
check "replay sends a resume turn to the failed unsettled planner" grep -qx 'send thread-0' "$stub/events.log"
check "resume turn instructs registering operator before handoff" grep -Fq 'git operator set --from source-thread' "$stub/send.message"
check "resume turn carries the full canonical planning prompt (board, epic task, range, launch, settle, RESULT)" \
    bash -c 'sed -n "/^Started by Dagu run /,\$p" "$1" | sed "1s/Started by Dagu run .*/Started by Dagu run NORM/" >"$1.body" && sed -n "/^Started by Dagu run /,\$p" "$2" | sed "1s/Started by Dagu run .*/Started by Dagu run NORM/" >"$2.body" && test -s "$1.body" && diff -u "$2.body" "$1.body"' _ "$stub/send.message" "$stub/start.message"

PRECREATE=settled run settled-replay v0.1.14
check "starts a new planner when earlier planner already settled" test -e "$stub/start.argv"
check "notifies for the replacement planner" grep -q -- '--url https://t3/thread-1' "$stub/notify.log"
check "succeeds after verifying replacement handoff" grep -q 'Result: Succeeded' <<<"$status"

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
