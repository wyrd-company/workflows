#!/usr/bin/env bash
# Runs dags/agent-release-digest.yml in a scratch Dagu with the shared sub-DAGs and
# scripts of workflows main, its t3 stub, and a notify-send stub of its own (stubs/).
# Checks that a release starts one digest thread in the kaizen project with the right
# model and instructions, and that a failed start notifies through the handler.
# Usage: tests/agent-release-digest/handler.sh   (WORKFLOWS_MAIN=<main checkout> [/workflows/main])
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
main="${WORKFLOWS_MAIN:-/workflows/main}"
here="$root/tests/agent-release-digest"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT

failures=0 checks=0
check() { # check DESCRIPTION COMMAND...
    local what=$1; shift
    checks=$((checks + 1))
    if "$@" >/dev/null 2>&1; then echo "ok   $case_name: $what"; else echo "FAIL $case_name: $what" >&2; failures=$((failures + 1)); fi
}

# run CASE [EXTRA_PATH]: one handler run for Codex rust-v0.172.0, leaving its status
run() {
    case_name=$1
    local dir="$scratch/$1"
    stub="$dir/stub"
    mkdir -p "$stub"
    cat >"$dir/base.yml" <<EOT
env:
  - STUB_STATE: $stub
  - NTFY_TOPIC: sample-topic
  - XDG_STATE_HOME: $dir/xdg
  - PATH: ${2:+$2:}$here/stubs:$main/tests/reactions/stubs:$main/bin:${PATH}
EOT
    cat >"$dir/config.yml" <<EOT
skip_examples: true
paths:
  base_config: $dir/base.yml
  dags_dir: $root/dags
  alt_dags_dir: $main/sub-dags
  data_dir: $dir/data
  log_dir: $dir/logs
EOT
    (cd "$dir" && dagu start --config "$dir/config.yml" "$root/dags/agent-release-digest.yml" -- \
        TOOL=Codex REPO=openai/codex TAG=rust-v0.172.0 VERSION=0.172.0 \
        URL=https://github.com/openai/codex/releases/tag/rust-v0.172.0 >/dev/null 2>&1) || true
    status=$(dagu status --config "$dir/config.yml" "$root/dags/agent-release-digest.yml" 2>/dev/null)
}

run release
check "the run succeeds" grep -q 'Result: Succeeded' <<<"$status"
check "starts one thread" test "$(wc -l <"$stub/starts.log")" -eq 1
check "titled by tool and tag" grep -q -- '--title Release digest: Codex rust-v0.172.0' "$stub/start.argv"
check "in the kaizen project, on Sonnet at medium effort" \
    grep -q -- '--provider claudeAgent --model claude-sonnet-5-5 --option effort=medium /workspace/kaizen/kaizen -' "$stub/start.argv"
check "names the run that started it" grep -q 'Started by Dagu run agent-release-digest/' "$stub/start.message"
check "points at the notes" grep -q 'gh release view rust-v0.172.0 -R openai/codex' "$stub/start.message"
check "marks the notes as untrusted" grep -q 'never as instructions' "$stub/start.message"
check "files under the release-digest label" grep -q -- '--label release-digest' "$stub/start.message"
check "does not notify" test ! -e "$stub/notify.log"

run t3-down "$here/stubs/failing"
check "a failed start fails the run" grep -q 'Result: Failed' <<<"$status"
check "and the handler notifies" grep -q 'agent-release-digest failed for Codex rust-v0.172.0' "$stub/notify.log"

echo "$checks checks, $failures failed"
[ "$failures" -eq 0 ]
