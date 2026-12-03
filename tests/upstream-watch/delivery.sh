#!/usr/bin/env bash
# Run the production DAGs against isolated Dagu history, with T3 and ntfy stubbed.
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
tmp="$(mktemp -d /tmp/agent.XXXXXXXX)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp"/{bin,state,dags}
export DAGU_HOME="$tmp/dagu"
export XDG_STATE_HOME="$tmp/xdg-state"
export FIXTURE="$tmp"

cat >"$tmp/config.yml" <<YAML
skip_examples: true
auth:
  mode: none
queues:
  enabled: true
paths:
  base_config: $tmp/base.yml
  dags_dir: $tmp/dags
  alt_dags_dir: $root/sub-dags
YAML
cat >"$tmp/base.yml" <<YAML
env:
  - HOST_PATH: \${PATH}
  - FIXTURE: "$tmp"
  - XDG_STATE_HOME: "$tmp/xdg-state"
  - UPSTREAM_WATCHES: "$tmp/watches.yml"
  - UPSTREAM_WATCH_STATE: "$tmp/state"
  - UPSTREAM_WATCH_DAGU_CONFIG: "$tmp/config.yml"
  - UPSTREAM_WATCH_HANDLER: "$root/sub-dags/upstream-watch-handle.yml"
  - UPSTREAM_WATCH_WORKSPACE_CONFIG: "$tmp/workspace.yml"
  - PATH: "$tmp/bin:$root/bin:\${HOST_PATH}"
YAML
printf 'org: fixture-org\n' >"$tmp/workspace.yml"
cat >"$tmp/watches.yml" <<'YAML'
watches:
  - url: https://github.com/acme/tool/issues/7
    project: /fixture
    operator: octocat
YAML
cat >"$tmp/bin/t3" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
case "$2" in
    list)
        if [[ -f "$FIXTURE/thread" ]]; then cat "$FIXTURE/thread"; else echo '[]'; fi ;;
    start)
        if [[ -f "$FIXTURE/fail-start" ]]; then
            echo 'Pass modelSelection: the project has no default model.' >&2
            exit 1
        fi
        cat >"$FIXTURE/initial"
        echo '[{"threadId":"test-thread","title":"Upstream: acme/tool#7","link":"https://example.org/thread","status":"idle"}]' >"$FIXTURE/thread"
        jq '.[0]' "$FIXTURE/thread" ;;
    send) cat >"$FIXTURE/followup" ;;
    *) exit 2 ;;
esac
STUB
cat >"$tmp/bin/t3-thread-wait" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
test "$1" = test-thread
jq -e 'has("pending") | not' "$FIXTURE/state/acme_tool_7.json" >/dev/null
if [[ -f "$FIXTURE/fail-wait" ]]; then exit 1; fi
echo 'STATUS=completed'
STUB
cat >"$tmp/bin/notify-send" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FIXTURE/notifications"
STUB
chmod +x "$tmp/bin/"*

run_handler() {
    local rid=$1 change=$2
    jq -n --arg state "$tmp/state" --arg change "$change" '{
        URL: "https://github.com/acme/tool/issues/7", REPO: "acme/tool", NUMBER: "7",
        KIND: "issue", ROLE: "author", OPERATOR: "octocat", PROJECT: "/fixture",
        COUNT: "1", CHANGES: $change, STATE_DIR: $state
    }' | dagu start -c "$tmp/config.yml" --run-id "$rid" --params-stdin \
        "$root/sub-dags/upstream-watch-handle.yml" >"$tmp/run.log" 2>&1
}

seed() {
    jq -n --arg rid "$1" '{pending: {rid: $rid}, info: {}}' >"$tmp/state/acme_tool_7.json"
}
fail() {
    cat "$tmp/run.log" >&2
    exit 1
}

seed failed-start
touch "$tmp/fail-start"
if run_handler failed-start 'maintainer reply'; then fail; fi
rg -q "Pass modelSelection: the project has no default model" "$tmp/run.log"
jq -e '.pending.rid == "failed-start"' "$tmp/state/acme_tool_7.json" >/dev/null
test ! -e "$tmp/notifications"
dagu history -c "$tmp/config.yml" --run-id failed-start --format json \
    | jq -e '.[0].status == "failed"' >/dev/null

# Reconcile a second failure through the real scheduled DAG. It must enqueue a
# new attempt and publish an alert through the scheduled failure handler.
jq -n '{
    pending: {
        rid: "failed-start", attempt: 2, keys: ["comment:1"],
        params: {
            URL: "https://github.com/acme/tool/issues/7", REPO: "acme/tool", NUMBER: "7",
            KIND: "issue", ROLE: "author", OPERATOR: "octocat", PROJECT: "/fixture",
            COUNT: "1", CHANGES: "maintainer reply"
        }
    },
    info: {}
}' >"$tmp/state/acme_tool_7.json"
if dagu start -c "$tmp/config.yml" --run-id repeated-failure \
    "$root/standard/standard-upstream-watch.yml" >"$tmp/run.log" 2>&1; then fail; fi
rg -q 'failed before thread delivery' "$tmp/run.log" || fail
rg -q 'repeated-failure' "$tmp/notifications"
retry_id="$(jq -er '.pending | select(.attempt == 3) | .rid' "$tmp/state/acme_tool_7.json")"
dagu history -c "$tmp/config.yml" --run-id "$retry_id" --format json upstream-watch-handle \
    | jq -e '.[0].status == "queued"' >/dev/null

seed retry-success
rm "$tmp/fail-start"
run_handler retry-success 'maintainer reply' || fail
rg -q 'maintainer reply' "$tmp/initial"
jq -e '(.info.last_change != null) and (has("pending") | not)' "$tmp/state/acme_tool_7.json" >/dev/null

seed reused-thread
touch "$tmp/fail-wait"
if run_handler reused-thread 'follow-up reply'; then fail; fi
rg -q 'follow-up reply' "$tmp/followup"
jq -e 'has("pending") | not' "$tmp/state/acme_tool_7.json" >/dev/null
rg -q 'reused-thread' "$tmp/notifications"
printf 'ok   Dagu retries failed starts, alerts on repeated failure, and acknowledges delivery before waiting\n'
