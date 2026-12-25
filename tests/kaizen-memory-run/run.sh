#!/usr/bin/env bash
# Checks kaizen-memory-run's plumbing with Dagu itself and a stand-in for the kaizen repository's run/run.py: the
# stages run in the design's order; a stage whose needs did not end done is skipped and the run goes on; a failed stage
# goes on to the last step, which runs whatever happened and ends the run failed; the failure handler calls
# notify-send naming the Dagu run; a run where every stage ends done ends succeeded and notifies nobody; the collection,
# and no other stage, has its turn before the conversation loader, and with no loader there nothing is asked of its
# server; and the code step refuses a checkout with no run/run.py. The stage logic (which stage needs which, the record, the brief) is the
# kaizen repository's, tested there (run/tests/test_run.py). Dagu runs with its own home and a base configuration
# that puts stand-ins for notify-send first on PATH, so nothing outside a temporary folder is read or written.
# Usage: tests/kaizen-memory-run/run.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failures=0
check() {
    local name="$1" want="$2" got="$3"
    if [ "$want" = "$got" ]; then
        echo "ok   $name"
    else
        echo "FAIL $name: expected '$want', got '$got'" >&2
        failures=$((failures + 1))
    fi
}

# The stand-in kaizen checkout: its Taskfile's memory-run task logs each call and answers as stub.conf says
kaizen="$tmp/kaizen"
mkdir -p "$kaizen/run" "$tmp/stubs" "$tmp/dagu"
touch "$kaizen/run/run.py"
cat > "$kaizen/Taskfile.yml" <<'YML'
version: "3"
tasks:
  memory-run:
    cmds:
      - sh {{.ROOT_DIR}}/stub.sh {{.CLI_ARGS}}
YML
cat > "$kaizen/stub.sh" <<'SH'
#!/bin/sh
# SKIP: stages whose needs did not end done; FAIL: the stage that fails; FINISH: the last step's exit
. "$(dirname "$0")/stub.conf"
echo "$*" >> "$(dirname "$0")/calls.log"
case "$1" in
  start) mkdir -p "$(dirname "$0")/work"; echo "$(dirname "$0")/work" ;;
  ready) case " $SKIP " in *" $2 "*) exit 1 ;; esac ;;
  stage)
    flock --nonblock --shared "$CONVERSATION_STORE_STATE/collection.lock" true || echo "$2" >> "$(dirname "$0")/turns.log"
    [ "$2" != "$FAIL" ] || exit 1 ;;
  finish) exit "$FINISH" ;;
esac
SH
cat > "$tmp/stubs/notify-send" <<SH
#!/bin/sh
echo "\$*" >> "$tmp/notify.log"
SH
cat > "$tmp/stubs/bao" <<SH
#!/bin/sh
echo "\$*" >> "$tmp/bao.log"
exit 1
SH
chmod +x "$tmp/stubs/notify-send" "$tmp/stubs/bao"

cat > "$tmp/dagu/config.yaml" <<YML
paths:
  dags_dir: $root/dags
  base_config: $tmp/dagu/base.yaml
YML
cat > "$tmp/dagu/base.yaml" <<YML
env:
  - PATH: $tmp/stubs:$root/bin:$PATH
  - CONVERSATION_STORE_STATE: $tmp/loader
YML

dagu_run() {   # the checkout, the run id, then the stub's settings
    local checkout="$1" id="$2"
    printf 'SKIP="%s"\nFAIL="%s"\nFINISH="%s"\n' "$3" "$4" "$5" > "$kaizen/stub.conf"
    rm -rf "$kaizen/calls.log" "$kaizen/turns.log" "$tmp/notify.log" "$tmp/loader"
    DAGU_HOME="$tmp/dagu" dagu start --config "$tmp/dagu/config.yaml" --run-id "$id" "$root/dags/kaizen-memory-run.yml" -- \
        KAIZEN="$checkout" > "$tmp/$id.out" 2>&1 && echo succeeded || echo failed
}
steps() {   # each step's state, in order, as "id:state"
    DAGU_HOME="$tmp/dagu" dagu status --config "$tmp/dagu/config.yaml" --run-id "$1" "$root/dags/kaizen-memory-run.yml" 2>&1 |
        sed -n 's/^[├└]─\([a-z_]*\) .*\[\([a-z]*\)\].*/\1:\2/p' | tr '\n' ' ' | sed 's/ $//'
}
stage_calls() { sed -n 's/^stage \([a-z-]*\).*/\1/p' "$kaizen/calls.log" | tr '\n' ' ' | sed 's/ $//'; }

all="collect heads news-feed listing session-summaries verdicts"

# Every stage ends done
check "a good night ends succeeded" succeeded "$(dagu_run "$kaizen" good-night "" "" 0)"
check "every stage runs, in the design's order" "$all" "$(stage_calls)"
check "the last step finishes the run" "finish --work $kaizen/work" "$(tail -n 1 "$kaizen/calls.log")"
check "a start passes the Dagu run" "start --dagu-run good-night" "$(sed -n 1p "$kaizen/calls.log")"
check "no step names an operator" "0" "$(grep -c -- '--operator' "$kaizen/calls.log" || true)"
check "a good night notifies nobody" "no" "$([ -e "$tmp/notify.log" ] && echo yes || echo no)"
check "the collection alone has its turn before the conversation loader" "collect" "$(cat "$kaizen/turns.log")"
check "with no loader there, its password is not read" "no" "$([ -e "$tmp/bao.log" ] && echo yes || echo no)"

# The collection fails: its step has the status that the stage ended with, and the run goes on
check "a failed collection ends the night failed" failed "$(dagu_run "$kaizen" no-collection "session-summaries verdicts" collect 1)"
check "and the stages that do not need it run" \
    "code:succeeded start:succeeded collect:failed heads:succeeded news_feed:succeeded listing:succeeded session_summaries:skipped verdicts:skipped brief:failed" \
    "$(steps no-collection)"

# heads fails: the stages that need it are skipped, the rest go on, and the last step runs and fails the run
check "a failed stage ends the night failed" failed "$(dagu_run "$kaizen" bad-night "listing session-summaries verdicts" heads 1)"
check "the stages that need a failed one are skipped, and the rest run" \
    "code:succeeded start:succeeded collect:succeeded heads:failed news_feed:succeeded listing:skipped session_summaries:skipped verdicts:skipped brief:failed" \
    "$(steps bad-night)"
check "a skipped stage's step runs nothing" "collect heads news-feed" "$(stage_calls)"
check "the last step runs after a failure" "finish" "$(tail -n 1 "$kaizen/calls.log" | cut -d' ' -f1)"
notice="$(cat "$tmp/notify.log" 2>/dev/null || true)"
check "the failure handler names the Dagu run" "yes" "$(grep -q 'Dagu run bad-night of kaizen-memory-run failed' <<<"$notice" && echo yes || echo no)"

# A failed last step alone, as when the brief could not be posted, fails the run and notifies
check "a brief not posted ends the night failed" failed "$(dagu_run "$kaizen" unposted "" "" 1)"
check "and notifies" "yes" "$([ -s "$tmp/notify.log" ] && echo yes || echo no)"

# The code step refuses a checkout with no run/run.py, and nothing else runs
check "a checkout with no run is refused" failed "$(dagu_run "$tmp/stubs" no-run "" "" 0)"
check "and starts nothing" "no" "$([ -s "$kaizen/calls.log" ] && echo yes || echo no)"

[ "$failures" -eq 0 ] || { echo "$failures check(s) failed" >&2; exit 1; }
echo "all checks passed"
