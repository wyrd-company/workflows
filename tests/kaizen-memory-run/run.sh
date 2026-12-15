#!/usr/bin/env bash
# Checks kaizen-memory-run's plumbing with Dagu itself and a stand-in for the kaizen repository's run/run.py: the
# stages run in the design's order; a stage whose needs did not end done is skipped and the run goes on; a failed stage
# goes on to the last step, which runs whatever happened and ends the run failed; the failure handler calls
# notify-send naming the Dagu run; a run where every stage ends done ends succeeded and notifies nobody; and the code
# step refuses a mode it does not know. The stage logic (which stage needs which, the record, the brief, the report) is
# the kaizen repository's, tested there (run/tests/test_run.py). Dagu runs with its own home and a base configuration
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
  stage) [ "$2" != "$FAIL" ] || exit 1 ;;
  finish) exit "$FINISH" ;;
esac
SH
cat > "$tmp/stubs/notify-send" <<SH
#!/bin/sh
echo "\$*" >> "$tmp/notify.log"
SH
chmod +x "$tmp/stubs/notify-send"

cat > "$tmp/dagu/config.yaml" <<YML
paths:
  dags_dir: $root/dags
  base_config: $tmp/dagu/base.yaml
YML
cat > "$tmp/dagu/base.yaml" <<YML
env:
  - PATH: $tmp/stubs:$root/bin:$PATH
YML

dagu_run() {   # MODE, run id, then the stub's settings
    local mode="$1" id="$2"
    printf 'SKIP="%s"\nFAIL="%s"\nFINISH="%s"\n' "$3" "$4" "$5" > "$kaizen/stub.conf"
    rm -f "$kaizen/calls.log" "$tmp/notify.log"
    DAGU_HOME="$tmp/dagu" dagu start --config "$tmp/dagu/config.yaml" --run-id "$id" "$root/dags/kaizen-memory-run.yml" -- \
        MODE="$mode" KAIZEN="$kaizen" > "$tmp/$id.out" 2>&1 && echo succeeded || echo failed
}
steps() {   # each step's state, in order, as "id:state"
    DAGU_HOME="$tmp/dagu" dagu status --config "$tmp/dagu/config.yaml" --run-id "$1" "$root/dags/kaizen-memory-run.yml" 2>&1 |
        sed -n 's/^[├└]─\([a-z_]*\) .*\[\([a-z]*\)\].*/\1:\2/p' | tr '\n' ' ' | sed 's/ $//'
}
stage_calls() { sed -n 's/^stage \([a-z-]*\).*/\1/p' "$kaizen/calls.log" | tr '\n' ' ' | sed 's/ $//'; }

all="collect routes pull-request-outcomes heads news-feed listing session-summaries verdicts vetting review pull-requests deletes issues links"

# Every stage ends done
check "a good night ends succeeded" succeeded "$(dagu_run test good-night "" "" 0)"
check "every stage runs, in the design's order" "$all" "$(stage_calls)"
check "the last step finishes the run with the operator" "finish --work $kaizen/work --operator boblangley" "$(tail -n 1 "$kaizen/calls.log")"
check "a start passes the mode and the Dagu run" "start --mode test --dagu-run good-night --since  --until  --record  --store " "$(sed -n 1p "$kaizen/calls.log")"
check "stage 1, the pull requests, the deletes and the issues commit and push as the operator" "4" "$(grep -cE '^stage (pull-request-outcomes|pull-requests|deletes|issues) --work [^ ]+ --operator boblangley$' "$kaizen/calls.log")"
check "a good night notifies nobody" "no" "$([ -e "$tmp/notify.log" ] && echo yes || echo no)"

# heads fails: the stages that need it are skipped, the rest go on, and the last step runs and fails the run
check "a failed stage ends the night failed" failed "$(dagu_run test bad-night "listing session-summaries verdicts vetting review" heads 1)"
check "the stages that need a failed one are skipped, and the rest run" \
    "code:succeeded start:succeeded collect:succeeded routes:succeeded pull_request_outcomes:succeeded heads:failed news_feed:succeeded listing:skipped session_summaries:skipped verdicts:skipped vetting:skipped review:skipped pull_requests:succeeded deletes:succeeded issues:succeeded links:succeeded brief:failed" \
    "$(steps bad-night)"
check "a skipped stage's step runs nothing" "collect routes pull-request-outcomes heads news-feed pull-requests deletes issues links" "$(stage_calls)"
check "the last step runs after a failure" "finish" "$(tail -n 1 "$kaizen/calls.log" | cut -d' ' -f1)"
notice="$(cat "$tmp/notify.log" 2>/dev/null || true)"
check "the failure handler names the Dagu run" "yes" "$(grep -q 'Dagu run bad-night of kaizen-memory-run failed' <<<"$notice" && echo yes || echo no)"

# routes fails: the pull requests, which need its projects, are skipped
check "a failed routes stage ends the night failed" failed "$(dagu_run test no-routes "pull-requests" routes 1)"
check "and skips the pull requests" "pull_requests:skipped" "$(steps no-routes | tr ' ' '\n' | grep '^pull_requests:')"

# A failed last step alone, as when the brief could not be posted, fails the run and notifies
check "a brief not posted ends the night failed" failed "$(dagu_run test unposted "" "" 1)"
check "and notifies" "yes" "$([ -s "$tmp/notify.log" ] && echo yes || echo no)"

# The code step refuses a mode it does not know, and nothing else runs
check "an unknown mode is refused" failed "$(dagu_run sometimes bad-mode "" "" 0)"
check "and starts nothing" "no" "$([ -s "$kaizen/calls.log" ] && echo yes || echo no)"

[ "$failures" -eq 0 ] || { echo "$failures check(s) failed" >&2; exit 1; }
echo "all checks passed"
