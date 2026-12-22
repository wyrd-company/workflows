#!/usr/bin/env bash
# Runs dags/kiroshi-release.yml in a scratch Dagu, with the shared sub-DAGs and scripts
# of workflows main, its t3 test stub and a notify-send stub of its own (stubs/), against
# a scratch kiroshi project whose release-inputs/*.json pin upstream T3 Code releases.
# Checks that a newer release starts the planning thread and notifies, that semver order
# beats lexical order, that prerelease inputs are ignored, that the pinned or an older
# release does nothing, and that missing/malformed inputs or watch params fail and notify.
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

# [INPUTS="0.1.9 0.1.16 0.1.17"] [BAD_INPUT=1] run NAME TAG [PARAM=VALUE...]: one handler run
run() {
    case_name=$1
    local tag=$2; shift 2
    local dir="$scratch/$case_name"
    stub="$dir/stub" project="$dir/kiroshi"
    mkdir -p "$stub" "$project/main/release-inputs"
    local inputs="${INPUTS-0.1.9 0.1.16 0.1.17}"
    for v in $inputs; do
        printf '{"schema": 1, "tag": "v%s", "version": "%s"}\n' "$v" "$v" \
            >"$project/main/release-inputs/v$v.json"
    done
    if [ "${BAD_INPUT:-0}" = "1" ]; then
        printf '{not json\n' >"$project/main/release-inputs/broken.json"
    fi
    cat >"$dir/base.yml" <<EOB
env:
  - STUB_STATE: $stub
  - STUB_T3_STATUS: ${STUB_T3_STATUS:-completed}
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
    (cd "$dir" && DAGU_HOME="$dir/dagu-home" dagu start --config "$dir/config.yml" "$root/dags/kiroshi-release.yml" -- \
        WATCH=kiroshi-t3code-stable TAG="$tag" VERSION="${tag#v}" PRERELEASE=false \
        URL="https://github.com/pingdotgg/t3code/releases/tag/$tag" \
        PROJECT="$project" OPERATOR_SOURCE=source-thread WAIT_SEC=30 POLL_SEC=1 "$@" >/dev/null 2>&1) || true
    status=$(DAGU_HOME="$dir/dagu-home" dagu status --config "$dir/config.yml" "$root/dags/kiroshi-release.yml" 2>/dev/null)
}
step() { grep -Eq "$1 .*\\[$2\\]|$1 \\[$2\\]" <<<"$status"; }

run newer v0.1.18
check "starts the planning thread" step plan succeeded
check "in the kiroshi project, on Gemini Neon at high thought level" \
    grep -q -- "--provider antigravity --model gemini-4-neon --option thought_level=high $project -" "$stub/start.argv"
check "titled for the release" grep -q -- '--title Refresh and plan Kiroshi release for T3 Code v0.1.18' "$stub/start.argv"
check "copying the operator from the source thread" grep -q 'git operator set --from source-thread' "$stub/start.message"
check "naming the latest semver pinned version (0.1.17 over 0.1.9)" grep -Fq 'is T3 Code 0.1.17 (`main/release-inputs/v0.1.17.json`)' "$stub/start.message"
check "and covering every release since it" grep -Fq 'cover every stable release after 0.1.17 up to v0.1.18' "$stub/start.message"
check "specifying boot,unit,browser for stock-reference.mjs" grep -Fq 'scripts/stock-reference.mjs` check and build (with `--checks boot,unit,browser`' "$stub/start.message"
check "specifying typecheck,boot,unit,browser for kiroshi-build.mjs" grep -Fq 'scripts/kiroshi-build.mjs` check and build with `--checks typecheck,boot,unit,browser`' "$stub/start.message"
check "and leaving no unexpanded template variables" bash -c '! grep -q "\${" "$1"' _ "$stub/start.message"
check "and the run that started it" grep -Eq 'Started by Dagu run kiroshi-release/[0-9A-Za-z-]+ \(watch kiroshi-t3code-stable\)' "$stub/start.message"
check "and notifies with the thread" grep -Fq -- '--url https://t3/thread-0' "$stub/notify.log"
check "and names Kiroshi in the notification title" grep -Fq 'T3 Code v0.1.18 released (Kiroshi)' "$stub/notify.log"
check "and waits for the planning thread to finish" step done succeeded

STUB_T3_STATUS=failed run failed-thread v0.1.18
check "a failed planning thread still sends the start notification" grep -Fq -- '--url https://t3/thread-0' "$stub/notify.log"
check "and fails the handler wait step" step done failed
check "failing the DAG run" grep -q 'Result: Failed' <<<"$status"
check "and alerting through handler_on.failure" grep -Fq 'kiroshi-release failed for v0.1.18' "$stub/notify.log"

run prerelease-nightly-replay v0.1.18-nightly.20261222.6600 PRERELEASE=true
check "rejects nightly prerelease replay" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for nightly prerelease" test ! -e "$stub/start.argv"
check "and alerts on nightly prerelease rejection" grep -Fq 'kiroshi-release failed for v0.1.18-nightly.20261222.6600' "$stub/notify.log"

run prerelease-flag-replay v0.1.18 PRERELEASE=true
check "rejects stable-looking tag marked PRERELEASE=true" grep -q 'Result: Failed' <<<"$status"
check "starts no thread when PRERELEASE=true" test ! -e "$stub/start.argv"

run non-stable-tag-replay v0.1.18-rc.1 PRERELEASE=unknown
check "rejects non-vX.Y.Z tag even when PRERELEASE is unknown" grep -q 'Result: Failed' <<<"$status"
check "starts no thread for non-vX.Y.Z tag" test ! -e "$stub/start.argv"

INPUTS="0.1.17 0.1.19-nightly.20261222.6600" run prerelease-ignored v0.1.18
check "ignores prerelease release inputs when finding latest stable pin" step plan succeeded
check "uses 0.1.17 as the pinned version" grep -Fq 'is T3 Code 0.1.17 (`main/release-inputs/v0.1.17.json`)' "$stub/start.message"

for tag in v0.1.17 v0.1.16; do
    run "not-newer-$tag" "$tag"
    check "succeeds" grep -q 'Result: Succeeded' <<<"$status"
    check "does not plan" step plan skipped
    check "starts no thread" test ! -e "$stub/start.argv"
    check "does not notify" test ! -e "$stub/notify.log"
done

INPUTS="" run no-inputs v0.1.18
check "missing release inputs fail the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 'kiroshi-release failed for v0.1.18' "$stub/notify.log"

BAD_INPUT=1 run bad-input-json v0.1.18
check "malformed release input fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"
check "and the handler notifies" grep -q 'kiroshi-release failed for v0.1.18' "$stub/notify.log"

run no-operator-source v0.1.18 OPERATOR_SOURCE=
check "an empty operator source fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"

run no-version v0.1.18 VERSION=
check "an empty version fails the run" grep -q 'Result: Failed' <<<"$status"
check "starts no thread" test ! -e "$stub/start.argv"

echo "$checks checks, $failures failed"
[ "$failures" -eq 0 ]
