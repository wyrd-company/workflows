#!/usr/bin/env bash
# Runs dags/kiroshi-release.yml in a scratch Dagu, with the shared sub-DAGs and scripts
# of workflows main, its t3/npm test stubs and local gh/notify-send stubs (stubs/),
# against a scratch kiroshi project whose release-inputs/*.json pin upstream T3 Code
# releases and whose packages/service/package.json pins @wyrd-company/t3code-lib.
# Checks that a published t3code-lib release advancing BOTH target T3 Code and
# t3code-lib starts the planning thread, instructs operator registration before handoff,
# top-level handoff and settle, notifies once, waits and verifies the structured RESULT
# line; that tag-only or unpublished-npm replays fail before planning or notifying; that
# advancing only one of the two pins does nothing; that an open running or confirmed
# thread is reused without duplicate sends/notifications while a replay after a failed
# unsettled planner sends a resume turn; that missing/failed/incomplete handoffs fail and
# alert; and that invalid tags, prereleases, API errors, or missing pins fail and alert.
# Usage: tests/kiroshi-release/handler.sh   (WORKFLOWS_MAIN=<main checkout> [/workflows/main])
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
RESULT: {"status":"handed_off","orchestrator_thread_id":"thread-kiroshi-orch-1"}'

# [INPUTS="0.1.9 0.1.16 0.1.17"] [PIN_LIB=0.11.0] [TARGET_T3=0.1.18] [BAD_INPUT=1]
# [GH_FAIL=1] [GH_RELEASE_MISSING=1] [GH_RELEASE_DRAFT=true] [GH_RELEASE_PRERELEASE=true]
# [NPM_PUBLISHED=0] [PRECREATE=open|settled] [STUB_T3_STATUS=STATUS]
# [STUB_T3_RUNNING_SHOWS=N] [STUB_T3_PENDING=N] [REPLY=TEXT] [REUSE_DIR=NAME]
# run NAME TAG [PARAM=VALUE...]
run() {
    case_name=$1
    local tag=$2; shift 2
    local dir="$scratch/${REUSE_DIR:-$case_name}"
    local -x DAGU_HOME="$dir/dagu-home"
    stub="$dir/stub" project="$dir/kiroshi"
    mkdir -p "$stub" "$project/main/release-inputs" "$project/main/packages/service"
    local inputs="${INPUTS-0.1.9 0.1.16 0.1.17}"
    for v in $inputs; do
        printf '{"schema": 1, "tag": "v%s", "version": "%s"}\n' "$v" "$v" \
            >"$project/main/release-inputs/v$v.json"
    done
    if [ "${BAD_INPUT:-0}" = "1" ]; then
        printf '{not json\n' >"$project/main/release-inputs/broken.json"
    fi
    if [ -n "${PIN_LIB-0.11.0}" ]; then
        printf '{"dependencies": {"@wyrd-company/t3code-lib": "%s"}}\n' "${PIN_LIB-0.11.0}" \
            >"$project/main/packages/service/package.json"
    fi
    local lib_ver="${tag#t3code-lib@}"
    if [ "${NPM_PUBLISHED:-1}" = "1" ]; then
        touch "$stub/npm-@wyrd-company_t3code-lib@$lib_ver"
    fi
    local expected_title="Refresh and plan Kiroshi release for T3 Code v${TARGET_T3-0.1.18} (t3code-lib $lib_ver)"
    if [ "${PRECREATE:-}" = "open" ]; then
        jq -n --arg title "$expected_title" \
            '[{threadId: "thread-existing", title: $title, status: "completed", archived: false, settled: false}]' \
            >"$stub/threads.json"
    elif [ "${PRECREATE:-}" = "settled" ]; then
        jq -n --arg title "$expected_title" \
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
  - STUB_TARGET_T3: ${TARGET_T3-0.1.18}
  - STUB_GH_FAIL: ${GH_FAIL:-0}
  - STUB_GH_RELEASE_MISSING: ${GH_RELEASE_MISSING:-0}
  - STUB_GH_RELEASE_DRAFT: ${GH_RELEASE_DRAFT:-false}
  - STUB_GH_RELEASE_PRERELEASE: ${GH_RELEASE_PRERELEASE:-false}
  - NTFY_TOPIC: sample-topic
  - XDG_STATE_HOME: $dir/xdg
  - PATH: $root/tests/kiroshi-release/stubs:$main/tests/reactions/stubs:$main/bin:${PATH}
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
    event_store=$(dagu config --config "$dir/config.yml" --values --format json |
        jq -er '.[] | select(.key == "paths.event_store_dir") | .value')
    if [[ "$event_store" != "$DAGU_HOME/logs/admin/events" ]]; then
        echo "Refusing to run test DAG: event store is outside the test Dagu home: $event_store" >&2
        exit 1
    fi
    (cd "$dir" && dagu start --config "$dir/config.yml" "$root/dags/kiroshi-release.yml" -- \
        WATCH=kiroshi-t3code-stable REPO=wyrd-company/t3code-client TAG="$tag" VERSION="$tag" PRERELEASE=false \
        URL="https://github.com/wyrd-company/t3code-client/releases/tag/$tag" \
        PROJECT="$project" OPERATOR_SOURCE=source-thread WAIT_SEC=30 NPM_WAIT_SEC=0 POLL_SEC=1 "$@" >/dev/null 2>&1) || true
    status=$(dagu status --config "$dir/config.yml" "$root/dags/kiroshi-release.yml" 2>/dev/null)
}
step() { grep -Eq "$1 .*\\[$2\\]|$1 \\[$2\\]" <<<"$status"; }

run newer t3code-lib@0.13.0
check "verifies published GitHub Release via gh api" \
    grep -Fq 'GH_REPO=wyrd-company/t3code-client gh api -X GET repos/wyrd-company/t3code-client/releases/tags/t3code-lib%400.13.0' "$stub/gh.log"
check "queries GitHub with GH_REPO for the t3code-lib release tag manifest" \
    grep -Fq 'GH_REPO=wyrd-company/t3code-client gh api -X GET repos/wyrd-company/t3code-client/contents/packages/t3code-lib/package.json -f ref=t3code-lib@0.13.0 --jq .content' "$stub/gh.log"
check "confirms npm publication before planning" step published succeeded
check "starts the planning thread" step plan succeeded
check "in the kiroshi project, on Gemini Neon at high thought level" \
    grep -q -- "--provider antigravity --model gemini-4-neon --option thought_level=high $project -" "$stub/start.argv"
check "titled with both target T3 Code and t3code-lib versions" \
    grep -q -- '--title Refresh and plan Kiroshi release for T3 Code v0.1.18 (t3code-lib 0.13.0)' "$stub/start.argv"
check "registering and confirming operator before commit, push, or handoff" \
    grep -Fq 'run `git operator set --from source-thread` and confirm `git operator` prints the operator handle first — before any commit, push, or `t3_thread_launch` handoff' "$stub/start.message"
check "naming the published t3code-lib release and target T3 Code version" \
    grep -Fq '`@wyrd-company/t3code-lib@0.13.0` (https://github.com/wyrd-company/t3code-client/releases/tag/t3code-lib@0.13.0) is published targeting upstream T3 Code v0.1.18' "$stub/start.message"
check "naming the latest semver pinned T3 version (0.1.17 over 0.1.9) and pinned lib" \
    grep -Fq 'is T3 Code 0.1.17 (`main/release-inputs/v0.1.17.json`) and `packages/service/package.json` pins `@wyrd-company/t3code-lib` 0.11.0' "$stub/start.message"
check "instructing the t3code-lib bump in packages/service/package.json" \
    grep -Fq 'bump `@wyrd-company/t3code-lib` in `packages/service/package.json` (and lockfile, service code, and tests as needed) from 0.11.0 to 0.13.0' "$stub/start.message"
check "forwarding newer t3code-lib with confirmation before handoff" \
    grep -Fq 'wait for its confirmation (via `t3_thread_wait`/`t3_thread_read` and the epic task record) that it recorded the updated target' "$stub/start.message"
check "resuming handoff when a planned epic lacks an orchestrator" \
    grep -Fq 'planned epic exists for v0.1.18 but its orchestrator was never launched' "$stub/start.message"
check "stopping without steps 4-5 when extending an older orchestrator, or confirming older stopped before any launch" \
    bash -c 'grep -Fq "stop without running steps 4–5" "$1" && grep -Fq "Before launching any new orchestrator — including when resuming a planned epic from step 2 — confirm no older-target Kiroshi refresh orchestrator is still running" "$1"' _ "$stub/start.message"
check "and covering every release since it" grep -Fq 'Cover every stable T3 Code release after 0.1.17 up to v0.1.18' "$stub/start.message"
check "specifying boot,unit,browser for stock-reference.mjs" grep -Fq 'scripts/stock-reference.mjs` check and build (with `--checks boot,unit,browser`' "$stub/start.message"
check "specifying typecheck,boot,unit,browser for kiroshi-build.mjs" grep -Fq 'scripts/kiroshi-build.mjs` check and build with `--checks typecheck,boot,unit,browser`' "$stub/start.message"
check "handing off to a top-level thread via t3_thread_launch without delegate_task" \
    grep -Fq 'using `t3_thread_launch` (not `delegate_task`, and without `notifyOnCompletion`), favoring Gemini Neon' "$stub/start.message"
check "and settling itself via t3_thread_organize" grep -Fq 'settle this thread with `t3_thread_organize` (`action: "settle"`)' "$stub/start.message"
check "and requiring a structured RESULT line" grep -Fq 'RESULT: {"status":"handed_off","orchestrator_thread_id":"<id>"}' "$stub/start.message"
check "and leaving no unexpanded template variables" bash -c '! grep -q "\${" "$1"' _ "$stub/start.message"
check "and the run that started it" grep -Eq 'Started by Dagu run kiroshi-release/[0-9A-Za-z-]+ \(watch kiroshi-t3code-stable\)' "$stub/start.message"
check "and notifies with the thread" grep -Fq -- '--url https://t3/thread-0' "$stub/notify.log"
check "and names Kiroshi in the notification title" grep -Fq 'T3 Code v0.1.18 ready for Kiroshi' "$stub/notify.log"
check "and waits for the planning thread to finish" step done succeeded
check "and verifies the handoff result" step verify succeeded

# Same target T3 Code with newer t3code-lib uses a distinct thread title
run same-target-newer-lib t3code-lib@0.13.1
check "uses a distinct title carrying t3code-lib 0.13.1" \
    grep -q -- '--title Refresh and plan Kiroshi release for T3 Code v0.1.18 (t3code-lib 0.13.1)' "$stub/start.argv"

# Publication guards before planning or notifying
GH_RELEASE_MISSING=1 run tag-only-replay t3code-lib@0.13.0 SOURCE=replay PRERELEASE=unknown PUBLISHED_AT=
check "rejects tag-only replay when no published GitHub Release exists" grep -q 'Result: Failed' <<<"$status"
check "fails release_check on tag-only replay" step release_check failed
check "starts no thread on tag-only replay" test ! -e "$stub/start.argv"
check "does not send start notification on tag-only replay" bash -c '! grep -Fq "ready for Kiroshi" "$1"' _ "$stub/notify.log"
check "alerts on tag-only replay failure" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

GH_RELEASE_DRAFT=true run draft-release-replay t3code-lib@0.13.0 SOURCE=replay PRERELEASE=unknown
check "rejects draft GitHub Release on replay" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for draft release" test ! -e "$stub/start.argv"

GH_RELEASE_PRERELEASE=true run prerelease-api-replay t3code-lib@0.13.0 SOURCE=replay PRERELEASE=unknown
check "rejects prerelease GitHub Release even when PRERELEASE=unknown" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for prerelease release" test ! -e "$stub/start.argv"

NPM_PUBLISHED=0 run npm-unpublished t3code-lib@0.13.0
check "fails when npm package is not yet published" grep -q 'Result: Failed' <<<"$status"
check "fails published step when npm is missing" step published failed
check "starts no thread before npm publication" test ! -e "$stub/start.argv"
check "does not send start notification before npm publication" bash -c '! grep -Fq "ready for Kiroshi" "$1"' _ "$stub/notify.log"
check "alerts when npm package is missing" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

# Planner RESULT validation
REPLY='Already covered.
RESULT: {"status":"skipped","reason":"active orchestrator already covers v0.1.18 and t3code-lib 0.13.0"}' run skipped-result t3code-lib@0.13.0
check "accepts a verified skipped result" grep -q 'Result: Succeeded' <<<"$status"
check "passes verify on skipped result" step verify succeeded

REPLY='Could not launch the orchestrator.' run missing-result t3code-lib@0.13.0
check "fails when planner finishes without RESULT line" grep -q 'Result: Failed' <<<"$status"
check "fails wait step on missing RESULT" step done failed
check "alerts on missing RESULT" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

REPLY='Blocked.
RESULT: {"status":"failed","reason":"launch failed"}' run failed-result t3code-lib@0.13.0
check "fails when planner reports failed RESULT" grep -q 'Result: Failed' <<<"$status"
check "fails wait step on failed RESULT" step done failed
check "alerts on failed RESULT" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

REPLY='Handed off.
RESULT: {"status":"handed_off"}' run missing-orch-id t3code-lib@0.13.0
check "fails when handed_off omits orchestrator_thread_id" grep -q 'Result: Failed' <<<"$status"
check "fails verify when orchestrator_thread_id is missing" step verify failed
check "alerts when orchestrator_thread_id is missing" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

PRECREATE=open run reused t3code-lib@0.13.0
check "succeeds when reusing an open confirmed thread" grep -q 'Result: Succeeded' <<<"$status"
check "reuses the thread without starting a new one" test ! -e "$stub/start.argv"
check "skips duplicate start notification" step tell skipped
check "writes no notification on reuse" test ! -e "$stub/notify.log"
check "does not send a duplicate turn to a confirmed planner" test ! -e "$stub/send.message"
check "still waits and verifies the reused thread" step verify succeeded

PRECREATE=open STUB_T3_RUNNING_SHOWS=1 run reused-running t3code-lib@0.13.0
check "succeeds when reusing a still-running planner" grep -q 'Result: Succeeded' <<<"$status"
check "skips duplicate start notification for running planner" step tell skipped
check "does not send a duplicate turn to a running planner" test ! -e "$stub/send.message"
check "waits until running planner finishes and verifies" step verify succeeded

for active_status in preparing queued starting; do
    PRECREATE=open STUB_T3_STATUS="$active_status" run "reused-$active_status" t3code-lib@0.13.0 WAIT_SEC=1
    check "does not send a duplicate turn while planner is $active_status" test ! -e "$stub/send.message"
    check "skips duplicate start notification while planner is $active_status" step tell skipped
done

PRECREATE=open STUB_T3_PENDING=1 run reused-pending-request t3code-lib@0.13.0
check "fails when reused thread waits on a pending request" grep -q 'Result: Failed' <<<"$status"
check "does not answer pending request with a resume message" test ! -e "$stub/send.message"

# Replay against the same isolated state after a failed unsettled planner sends a self-contained resume turn
REPLY='Blocked.
RESULT: {"status":"failed","reason":"t3_thread_launch failed"}' run replay-failed-1 t3code-lib@0.13.0
check "first run fails on failed planner RESULT" grep -q 'Result: Failed' <<<"$status"
check "first run recorded one start and no send" bash -c 'grep -qx "start thread-0" "$1" && ! grep -q "^send " "$1"' _ "$stub/events.log"
REUSE_DIR=replay-failed-1 REPLY='Blocked.
RESULT: {"status":"failed","reason":"t3_thread_launch failed"}' run replay-failed-2 t3code-lib@0.13.0
check "replay reuses the open planner without starting a duplicate" bash -c '[ "$(grep -c "^start " "$1")" -eq 1 ]' _ "$stub/events.log"
check "replay skips duplicate start notification" step tell skipped
check "replay sends a resume turn to the failed unsettled planner" grep -qx 'send thread-0' "$stub/events.log"
check "resume turn instructs registering operator before handoff" grep -Fq 'git operator set --from source-thread' "$stub/send.message"
check "resume turn carries the full canonical planning prompt (board, epic task, stale lib update, checks, launch, settle, RESULT)" \
    bash -c 'sed -n "/^Started by Dagu run /,\$p" "$1" | sed "1s/Started by Dagu run .*/Started by Dagu run NORM/" >"$1.body" && sed -n "/^Started by Dagu run /,\$p" "$2" | sed "1s/Started by Dagu run .*/Started by Dagu run NORM/" >"$2.body" && test -s "$1.body" && diff -u "$2.body" "$1.body"' _ "$stub/send.message" "$stub/start.message"

PRECREATE=settled run settled-replay t3code-lib@0.13.0
check "starts a new planner when earlier planner already settled" test -e "$stub/start.argv"
check "notifies for the replacement planner" grep -Fq -- '--url https://t3/thread-1' "$stub/notify.log"
check "succeeds after verifying replacement handoff" grep -q 'Result: Succeeded' <<<"$status"

STUB_T3_STATUS=failed run failed-thread t3code-lib@0.13.0
check "a failed planning thread still sends the start notification" grep -Fq -- '--url https://t3/thread-0' "$stub/notify.log"
check "and fails the handler wait step" step done failed
check "failing the DAG run" grep -q 'Result: Failed' <<<"$status"
check "and alerting through handler_on.failure" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

# Must be BOTH new T3 Code AND new t3code-lib
TARGET_T3=0.1.17 run lib-only-bump t3code-lib@0.13.1
check "skips when t3code-lib is newer but target T3 Code is unchanged" grep -q 'Result: Succeeded' <<<"$status"
check "does not plan on lib-only bump" step plan skipped
check "starts no thread on lib-only bump" test ! -e "$stub/start.argv"
check "does not notify on lib-only bump" test ! -e "$stub/notify.log"

TARGET_T3=0.1.16 run t3-older t3code-lib@0.13.0
check "skips when target T3 Code is older than pinned" grep -q 'Result: Succeeded' <<<"$status"
check "does not plan when target T3 Code is older" step plan skipped
check "starts no thread when target T3 Code is older" test ! -e "$stub/start.argv"

TARGET_T3=0.1.18 run lib-not-newer t3code-lib@0.11.0
check "skips when target T3 Code is newer but t3code-lib is unchanged" grep -q 'Result: Succeeded' <<<"$status"
check "does not plan when t3code-lib is unchanged" step plan skipped
check "starts no thread when t3code-lib is unchanged" test ! -e "$stub/start.argv"

TARGET_T3=0.1.18 run lib-older t3code-lib@0.10.0
check "skips when target T3 Code is newer but t3code-lib is older" grep -q 'Result: Succeeded' <<<"$status"
check "does not plan when t3code-lib is older" step plan skipped
check "starts no thread when t3code-lib is older" test ! -e "$stub/start.argv"

INPUTS="0.1.17 0.1.19-nightly.20261222.6600" run prerelease-ignored t3code-lib@0.13.0
check "ignores prerelease release inputs when finding latest stable pin" step plan succeeded
check "uses 0.1.17 as the pinned version" grep -Fq 'is T3 Code 0.1.17 (`main/release-inputs/v0.1.17.json`)' "$stub/start.message"

# Rejections and failure paths
run prerelease-tag-replay t3code-lib@0.13.0-rc.1 PRERELEASE=true
check "rejects prerelease t3code-lib replay" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for prerelease t3code-lib" test ! -e "$stub/start.argv"
check "alerts on prerelease rejection" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0-rc.1' "$stub/notify.log"

run prerelease-flag-replay t3code-lib@0.13.0 PRERELEASE=true
check "rejects stable-looking tag marked PRERELEASE=true" grep -q 'Result: Failed' <<<"$status"
check "starts no thread when PRERELEASE=true" test ! -e "$stub/start.argv"

run non-lib-tag-replay t3code-cli@0.3.3 PRERELEASE=false
check "rejects non-t3code-lib tag" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for non-t3code-lib tag" test ! -e "$stub/start.argv"

TARGET_T3=0.1.18-nightly.20261222.6600 run prerelease-target-t3 t3code-lib@0.13.0
check "rejects prerelease target T3 Code version" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for prerelease target T3 Code" test ! -e "$stub/start.argv"
check "alerts on prerelease target T3 Code" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

GH_FAIL=1 run gh-api-fail t3code-lib@0.13.0
check "GitHub API failure fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread on GitHub API failure" test ! -e "$stub/start.argv"
check "alerts on GitHub API failure" grep -Fq 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

INPUTS="" run no-inputs t3code-lib@0.13.0
check "missing release inputs fail the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

BAD_INPUT=1 run bad-input-json t3code-lib@0.13.0
check "malformed release input fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

PIN_LIB="" run no-lib-pin t3code-lib@0.13.0
check "missing t3code-lib pin fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 'kiroshi-release failed for t3code-lib@0.13.0' "$stub/notify.log"

run no-operator-source t3code-lib@0.13.0 OPERATOR_SOURCE=
check "an empty operator source fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"

run no-repo t3code-lib@0.13.0 REPO=
check "an empty repo fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "records the expected failure in the test event store" jq -es \
    'any(.[]; .dag_name == "kiroshi-release" and .type == "dag.run.failed")' "$event_store"/inbox/*.json

echo "$checks checks, $failures failed"
[ "$failures" -eq 0 ]
