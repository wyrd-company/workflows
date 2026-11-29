#!/usr/bin/env bash
# Exercises bin/workspace-checkouts against local bare repositories standing in for
# GitHub, with trowel stubbed to validate nothing. Checks the registry (built-ins,
# globs, checkouts it cannot follow), which checkouts a push fast-forwards, the guards
# that leave a checkout alone, and the Trowel snippet. Also checks that
# workspace-update-checkouts pulls only for a branch push, and still refreshes the
# snippet after a failed pull. No network, no real Trowel.
# Usage: tests/workspace-update-checkouts/route.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
bin="$root/bin/workspace-checkouts"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failures=0
checks=0
pass() { checks=$((checks + 1)); echo "ok   $1"; }
fail() { checks=$((checks + 1)); failures=$((failures + 1)); echo "FAIL $1" >&2; }
quiet() { "$@" >/dev/null 2>&1; }
check() { local name="$1"; shift; if "$@"; then pass "$name"; else fail "$name"; fi; }

g() { git -c user.name=test -c user.email=test@example.com -c init.defaultBranch=main -c advice.detachedHead=false "$@"; }

# origin REPO: a bare repository at gh/<owner>/<name>.git with branches main and workspace/a
origin() {
    local bare="$tmp/gh/$1.git" seed="$tmp/seed/$1"
    g init -q --bare "$bare"
    g clone -q "$bare" "$seed" 2>/dev/null
    g -C "$seed" commit -q --allow-empty -m one
    g -C "$seed" push -q origin HEAD:main HEAD:workspace/a HEAD:workspace/b
}
# advance REPO BRANCH: push a new commit to BRANCH of REPO
advance() {
    local seed="$tmp/seed/$1"
    g -C "$seed" fetch -q origin "$2"
    g -C "$seed" checkout -q -B "$2" FETCH_HEAD
    g -C "$seed" commit -q --allow-empty -m "advance $2"
    g -C "$seed" push -q origin "$2"
}
clone() { g clone -q -b "$3" "$tmp/gh/$1.git" "$2"; }
head_of() { g -C "$1" rev-parse HEAD; }
tip_of() { g -C "$tmp/gh/$1.git" rev-parse "$2"; }

origin acme/workflows
origin acme/tools
origin acme/other
clone acme/workflows "$tmp/w/main" main
clone acme/workflows "$tmp/w/local" workspace/a
clone acme/tools "$tmp/p/tools/main" main
clone acme/other "$tmp/p/other/main" main
clone acme/tools "$tmp/p/dirty/main" main
mkdir -p "$tmp/p/plain/main"
clone acme/tools "$tmp/p/detached/main" main
g -C "$tmp/p/detached/main" checkout -q --detach

cat >"$tmp/checkouts.yml" <<EOF
checkouts:
  - $tmp/p/*/main
  - $tmp/p/tools/main
  - $tmp/missing/*
EOF
mkdir -p "$tmp/stubs" "$tmp/trowel/conf.d"
printf '#!/bin/sh\nexit 0\n' >"$tmp/stubs/trowel"
chmod +x "$tmp/stubs/trowel"
echo 'subjects: []' >"$tmp/trowel/config.yml"

export WORKSPACE_CHECKOUTS="$tmp/checkouts.yml"
export WORKSPACE_CHECKOUTS_BUILTIN="$tmp/w/main $tmp/w/local"
export WORKSPACE_CHECKOUTS_TROWEL_CONFIG="$tmp/trowel/config.yml"
export WORKSPACE_CHECKOUTS_TROWEL="$tmp/stubs/trowel"
export WORKSPACE_CHECKOUTS_WORKSPACE=test

# --- list
list="$("$bin" list 2>"$tmp/list.err")"
expected="$(printf '%s\n' \
    "$tmp/w/main	acme/workflows	refs/heads/main" \
    "$tmp/w/local	acme/workflows	refs/heads/workspace/a" \
    "$tmp/p/dirty/main	acme/tools	refs/heads/main" \
    "$tmp/p/other/main	acme/other	refs/heads/main" \
    "$tmp/p/tools/main	acme/tools	refs/heads/main")"
check "list: built-ins, then globs, each checkout once" [ "$list" = "$expected" ]
check "list: ignores a detached head" grep -q "detached/main is on a detached head" "$tmp/list.err"
check "list: ignores a folder that is not a checkout" grep -q "plain/main is not a Git checkout" "$tmp/list.err"

# --- route
route() { REPO="$1" REF="$2" SHA="${3:-}" "$bin" route >"$tmp/route.out" 2>"$tmp/route.err"; }

advance acme/workflows workspace/a
advance acme/workflows workspace/b
main_before="$(head_of "$tmp/w/main")"
check "route: a push to the workspace branch succeeds" route acme/workflows refs/heads/workspace/a
check "route: fast-forwards the checkout on that branch" [ "$(head_of "$tmp/w/local")" = "$(tip_of acme/workflows workspace/a)" ]
check "route: leaves a checkout on another branch of the repository" [ "$(head_of "$tmp/w/main")" = "$main_before" ]

check "route: a push to another workspace's branch succeeds" route acme/workflows refs/heads/workspace/b
check "route: says no checkout tracks it" grep -q "no checkout tracks acme/workflows workspace/b" "$tmp/route.out"

advance acme/workflows main
advance acme/tools main
tools_before="$(head_of "$tmp/p/tools/main")"
check "route: matches the repository case-insensitively" route Acme/Workflows refs/heads/main
check "route: fast-forwards main" [ "$(head_of "$tmp/w/main")" = "$(tip_of acme/workflows main)" ]
check "route: leaves another repository's checkout on the same branch" [ "$(head_of "$tmp/p/tools/main")" = "$tools_before" ]

advance acme/tools main
echo change >"$tmp/p/dirty/main/tracked"
g -C "$tmp/p/dirty/main" add tracked
dirty_before="$(head_of "$tmp/p/dirty/main")"
if route acme/tools refs/heads/main; then fail "route: exits 1 for a dirty checkout"; else pass "route: exits 1 for a dirty checkout"; fi
check "route: reports the dirty checkout" grep -q "dirty/main has uncommitted changes" "$tmp/route.err"
check "route: leaves the dirty checkout where it was" [ "$(head_of "$tmp/p/dirty/main")" = "$dirty_before" ]
check "route: still fast-forwards the clean checkout" [ "$(head_of "$tmp/p/tools/main")" = "$(tip_of acme/tools main)" ]
g -C "$tmp/p/dirty/main" reset -q --hard

advance acme/other main
g -C "$tmp/p/other/main" commit -q --allow-empty -m "local work"
local_work="$(head_of "$tmp/p/other/main")"
if route acme/other refs/heads/main; then fail "route: exits 1 for a diverged checkout"; else pass "route: exits 1 for a diverged checkout"; fi
check "route: reports the diverged checkout" grep -q "other/main cannot fast-forward" "$tmp/route.err"
check "route: keeps the local commit" [ "$(head_of "$tmp/p/other/main")" = "$local_work" ]

check "route: a deleted branch pulls nothing" route acme/tools refs/heads/main 0000000000000000000000000000000000000000
check "route: says the branch was deleted" grep -q "push deleted" "$tmp/route.out"

# --- trowel
check "trowel: writes the snippet" quiet "$bin" trowel
snippet="$tmp/trowel/conf.d/50-workspace-checkouts.yml"
check "trowel: one subject per repository" [ "$(grep -c 'subject: github\.' "$snippet")" = 3 ]
for r in acme.workflows acme.tools acme.other; do
    check "trowel: subscribes to $r pushes" grep -q "subject: github.$r.push.none" "$snippet"
done
check "trowel: names relays by workspace" grep -q "name: test-checkouts-acme-workflows" "$snippet"
check "trowel: the snippet is YAML with three subjects" quiet yq -e '.subjects | length == 3' "$snippet"
check "trowel: enqueues workspace-update-checkouts" grep -q "sub-dags/workspace-update-checkouts.yml" "$snippet"
printf '#!/bin/sh\necho "bad config" >&2\nexit 1\n' >"$tmp/stubs/trowel"
echo "checkouts: [$tmp/w/main]" >"$tmp/checkouts.yml"
before="$(cat "$snippet")"
if "$bin" trowel 2>"$tmp/trowel.err"; then fail "trowel: exits 1 when the result does not validate"; else pass "trowel: exits 1 when the result does not validate"; fi
check "trowel: keeps the live snippet when the result does not validate" [ "$(cat "$snippet")" = "$before" ]
printf '#!/bin/sh\nexit 0\n' >"$tmp/stubs/trowel"
WORKSPACE_CHECKOUTS_BUILTIN="" WORKSPACE_CHECKOUTS="$tmp/none.yml" "$bin" trowel >/dev/null
check "trowel: removes the snippet when nothing is registered" [ ! -e "$snippet" ]

# --- the DAG, run for real with workspace-checkouts stubbed to record its calls
home="$tmp/dagu"
mkdir -p "$tmp/dagstubs"
cat >"$tmp/dagstubs/workspace-checkouts" <<EOF
#!/bin/sh
echo "\$1" >>"$tmp/calls"
[ "\$1" != route ] || [ ! -e "$tmp/route-fails" ] || exit 1
EOF
chmod +x "$tmp/dagstubs/workspace-checkouts"
# dag EXPECTED_CALLS RESULT PARAM...: the run ends in RESULT after calling the stub with EXPECTED_CALLS
dag() {
    local want="$1" result="$2" out calls
    shift 2
    rm -f "$tmp/calls"
    out="$(PATH="$tmp/dagstubs:$PATH" dagu start --dagu-home "$home" "$root/sub-dags/workspace-update-checkouts.yml" -- "$@" 2>&1)" || true
    calls="$(paste -sd' ' "$tmp/calls" 2>/dev/null || true)"
    if [ "$calls" = "$want" ] && grep -Fq "Result: $result" <<<"$out"; then
        pass "dag $*: calls '$want', $result"
    else
        fail "dag $*: expected calls '$want' and $result, got '$calls'"
        echo "$out" >&2
    fi
}
dag "route trowel" Succeeded REPO=acme/tools REF=refs/heads/main
dag "trowel" Succeeded REPO=acme/tools REF=refs/tags/1.0.0
dag "trowel" Succeeded
# Dagu does not pass the test's environment to the step, so a file says route fails
touch "$tmp/route-fails"
dag "route trowel" Failed REPO=acme/tools REF=refs/heads/main

if [ "$failures" -ne 0 ] || [ "$checks" -lt 30 ]; then
    echo "FAILED: $failures of $checks checks" >&2
    exit 1
fi
echo "PASSED: $checks checks"
