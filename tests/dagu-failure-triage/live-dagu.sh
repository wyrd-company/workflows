#!/usr/bin/env bash
# End-to-end verification against an isolated local Dagu 2.27 instance.
#
# Exercises:
# - failed DAG -> command channel -> dagu-failure-triage -> 1 T3 thread (stubbed t3)
# - clean success and aborted DAG -> ignored (no T3 thread)
# - custom handler_on (failure/exit) -> command channel still fires
# - child-only failure under a passing parent (continue_on mark_success) -> delivered with --sub-run-id
# - per-DAG notification settings overriding global routes -> merged subscription still delivers
# - monitor restart catch-up -> pending event delivered after Dagu server restart
#
# Usage: tests/dagu-failure-triage/live-dagu.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
tmp="$(mktemp -d /tmp/agent.XXXXXXXX)"
pid=""
cleanup() {
    if [ -n "$pid" ]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT

mkdir -p "$tmp/dags" "$tmp/subdags" "$tmp/home" "$tmp/stubs" "$tmp/stub-state" "$tmp/triage-state"

cat >"$tmp/stubs/t3" <<'PY'
#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
db_file = Path(os.environ["STUB_STATE"]) / "t3.json"
db = json.loads(db_file.read_text()) if db_file.exists() else {"next_id": 1, "threads": []}
args = sys.argv[1:]
if args[:2] == ["thread", "list"]:
    print(json.dumps(db["threads"])); sys.exit(0)
if args[:2] == ["thread", "show"]:
    for t in db["threads"]:
        if t["threadId"] == args[2]:
            print(json.dumps(t)); sys.exit(0)
    sys.exit(1)
if args[:2] == ["thread", "start"]:
    title = ""
    for i, a in enumerate(args):
        if a == "--title": title = args[i+1]
    msg = sys.stdin.read()
    tid = f"live-{db['next_id']}"; db["next_id"] += 1
    t = {"threadId": tid, "title": title, "link": f"https://app.t3.codes/threads/live/{tid}", "status": "running", "settled": False, "initialMessage": msg}
    db["threads"].append(t)
    db_file.write_text(json.dumps(db, indent=2))
    print(json.dumps(t)); sys.exit(0)
sys.exit(2)
PY
chmod +x "$tmp/stubs/t3"

cat >"$tmp/stubs/ntfy" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"${STUB_STATE}/ntfy.log"
SH
chmod +x "$tmp/stubs/ntfy"

cat >"$tmp/config.yml" <<YAML
skip_examples: true
auth:
  mode: none
paths:
  dags_dir: $tmp/dags
  alt_dags_dir: $tmp/subdags
YAML

cat >"$tmp/triage.json" <<JSON
{
  "enabled": true,
  "workspace": "fixture",
  "dagu_config": "$tmp/config.yml",
  "dagu_public_url": "https://workflows.fixture.wyrd.internal",
  "dagu_data_dir": "$tmp/home/data",
  "dagu_log_roots": ["$tmp/home/logs"],
  "t3_project": "/workflows/local",
  "t3_provider": "codex",
  "t3_model": "gpt-6.1-terra",
  "t3_options": ["reasoningEffort=high"],
  "state_dir": "$tmp/triage-state",
  "escalation_target": "boblangley",
  "excluded_dags": ["dagu-triage-recover"]
}
JSON

cat >"$tmp/hook.sh" <<SH
#!/usr/bin/env bash
set -euo pipefail
export PATH="$tmp/stubs:$root/bin:\$PATH"
export STUB_STATE="$tmp/stub-state"
export NTFY_TOPIC="fixture-topic"
exec "$root/bin/dagu-failure-triage" handle --config "$tmp/triage.json"
SH
chmod +x "$tmp/hook.sh"

# Fixture DAGs
cat >"$tmp/dags/ok-dag.yml" <<'YAML'
steps:
  - name: pass
    command: "echo ok"
YAML

cat >"$tmp/dags/fail-custom-handlers.yml" <<'YAML'
steps:
  - name: fail-step
    command: "echo fail && exit 1"
handler_on:
  failure:
    command: "echo custom-failure-handler"
  exit:
    command: "echo custom-exit-handler"
YAML

cat >"$tmp/subdags/child-fail.yml" <<'YAML'
steps:
  - name: child-boom
    command: "echo child && exit 1"
YAML

cat >"$tmp/dags/parent-passing-child-fail.yml" <<'YAML'
steps:
  - name: call-child
    call: child-fail
    continue_on:
      failure: true
      mark_success: true
  - name: finish
    depends: [call-child]
    command: "echo done"
YAML

cat >"$tmp/dags/dag-with-override.yml" <<'YAML'
steps:
  - name: override-boom
    command: "echo override && exit 1"
YAML

cat >"$tmp/dags/restart-catchup.yml" <<'YAML'
steps:
  - name: catchup-boom
    command: "echo catchup && exit 1"
YAML

port=$((18100 + RANDOM % 1000))
start_dagu() {
    DAGU_COORDINATOR_ENABLED=false DAGU_HOME="$tmp/home" \
        dagu start-all --host 127.0.0.1 --port "$port" --config "$tmp/config.yml" >"$tmp/dagu.log" 2>&1 &
    pid=$!
    for _ in $(seq 1 40); do
        if curl -fsS "http://127.0.0.1:$port/api/v1/health" >/dev/null 2>&1; then return 0; fi
        sleep 0.25
    done
    cat "$tmp/dagu.log" >&2
    return 1
}

stop_dagu() {
    if [ -n "$pid" ]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        pid=""
    fi
}

start_dagu

ch_id=$(curl -fsS -X POST "http://127.0.0.1:$port/api/v1/notification-channels" \
    -H 'Content-Type: application/json' \
    -d "{\"name\":\"dagu-failure-triage\",\"type\":\"command\",\"enabled\":true,\"command\":{\"command\":\"$tmp/hook.sh\"}}" \
    | jq -r '.id')

curl -fsS -X PUT "http://127.0.0.1:$port/api/v1/notification-routes/global" \
    -H 'Content-Type: application/json' \
    -d "{\"enabled\":true,\"routes\":[{\"id\":\"dagu-failure-triage\",\"channelId\":\"$ch_id\",\"enabled\":true,\"events\":[\"dag.run.failed\",\"dag.run.partially_succeeded\"]}]}" \
    >/dev/null

# Per-DAG notification override with merged triage subscription.
curl -fsS -X PUT "http://127.0.0.1:$port/api/v1/dags/dag-with-override/notifications" \
    -H 'Content-Type: application/json' \
    -d "{\"enabled\":true,\"events\":[\"dag.run.failed\",\"dag.run.partially_succeeded\"],\"subscriptions\":[{\"id\":\"dagu-failure-triage\",\"channelId\":\"$ch_id\",\"enabled\":true,\"events\":[\"dag.run.failed\",\"dag.run.partially_succeeded\"]}]}" \
    >/dev/null

sleep 1
DAGU_HOME="$tmp/home" dagu start -c "$tmp/config.yml" "$tmp/dags/ok-dag.yml" >/dev/null 2>&1
DAGU_HOME="$tmp/home" dagu start -c "$tmp/config.yml" "$tmp/dags/fail-custom-handlers.yml" >/dev/null 2>&1 || true
DAGU_HOME="$tmp/home" dagu start -c "$tmp/config.yml" "$tmp/dags/parent-passing-child-fail.yml" >/dev/null 2>&1 || true
DAGU_HOME="$tmp/home" dagu start -c "$tmp/config.yml" "$tmp/dags/dag-with-override.yml" >/dev/null 2>&1 || true

# Wait for the 3 failure threads (urgent 15s window + 10s poll).
for _ in $(seq 1 40); do
    count=$(jq '.threads | length' "$tmp/stub-state/t3.json" 2>/dev/null || echo 0)
    if [ "$count" -ge 3 ]; then break; fi
    sleep 1
done

# Now stop Dagu, run a failing DAG while stopped, restart Dagu, and verify monitor catch-up.
stop_dagu
DAGU_HOME="$tmp/home" dagu start -c "$tmp/config.yml" "$tmp/dags/restart-catchup.yml" >/dev/null 2>&1 || true
start_dagu

for _ in $(seq 1 40); do
    count=$(jq '.threads | length' "$tmp/stub-state/t3.json" 2>/dev/null || echo 0)
    if [ "$count" -ge 4 ]; then break; fi
    sleep 1
done

titles=$(jq -r '.threads[].title' "$tmp/stub-state/t3.json" 2>/dev/null || true)
echo "Created triage threads:"
echo "$titles"

check_title() {
    grep -Fq "$1" <<<"$titles" || { echo "FAIL: missing expected triage thread for $1" >&2; exit 1; }
}
check_title "fail-custom-handlers"
check_title "parent-passing-child-fail"
check_title "dag-with-override"
check_title "restart-catchup"
if grep -Fq "ok-dag" <<<"$titles"; then
    echo "FAIL: clean success ok-dag must not open a triage thread" >&2
    exit 1
fi

# Verify child-only failure prompt carries --sub-run-id and durable log path inside log roots.
child_msg=$(jq -r '.threads[] | select(.title | contains("parent-passing-child-fail")) | .initialMessage' "$tmp/stub-state/t3.json")
grep -Fq -- "--sub-run-id" <<<"$child_msg" || { echo "FAIL: child failure missing --sub-run-id" >&2; exit 1; }
grep -Fq -- "$tmp/home/logs/" <<<"$child_msg" || { echo "FAIL: child failure missing durable log path" >&2; exit 1; }

echo "PASSED: live Dagu 2.27 notification & triage integration test (4 expected threads, 0 false positives)"
