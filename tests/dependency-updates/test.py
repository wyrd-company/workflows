#!/usr/bin/env -S python3 -I
"""Exercises bin/dependency-updates with gh, Dagu, T3 and git-operator stubbed.

Usage: tests/dependency-updates/test.py
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BIN = os.path.join(ROOT, "bin", "dependency-updates")
REPO = "wyrd-company/example"
A, B, C = "a" * 40, "b" * 40, "c" * 40
OLD = "2000-01-01T00:00:00Z"
NOW = "2999-01-01T00:00:00Z"

BASE = {
    "prs": {REPO: [
        {"number": 7, "headRefOid": B, "url": f"https://github.com/{REPO}/pull/7"},
        {"number": 5, "headRefOid": A, "url": f"https://github.com/{REPO}/pull/5"},
    ]},
    "checks": {f"{REPO}#5": ["pass", "fail"], f"{REPO}#7": ["pass"]},
    "commit_date": OLD,
    "thread": "thread-1",
    "pull": {"user": {"login": "renovate[bot]"}, "state": "open", "merged": False,
             "head": {"sha": A, "repo": {"full_name": REPO}}, "base": {"ref": "main"}},
    "reviews": [{"user": {"login": "wyrd-codex[bot]"}, "state": "APPROVED", "commit_id": A,
                 "submitted_at": "2026-01-01T00:00:00Z"}],
    "compare": "ahead",
    "patch": "ok",
}

tmp = tempfile.mkdtemp()
stubs = os.path.join(tmp, "bin")
os.mkdir(stubs)
for tool in ("gh", "dagu", "t3-thread-start", "t3-thread-wait", "git-operator"):
    os.symlink(os.path.join(HERE, "stub.py"), os.path.join(stubs, tool))
config = os.path.join(tmp, "config.yml")
with open(config, "w") as f:
    f.write(f"project: /workspace/example\noperator: someone\nrepos: [{REPO}]\n")
failures = []


def run(args, fixture, stdin="", env_extra=None):
    fx_path, log_path = os.path.join(tmp, "fixture.json"), os.path.join(tmp, "log.jsonl")
    with open(fx_path, "w") as f:
        json.dump(fixture, f)
    open(log_path, "w").close()
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin", "HOME": tmp, "DU_FIXTURE": fx_path, "DU_LOG": log_path,
        "DU_BIN": BIN, "DEPENDENCY_UPDATES_CONFIG": config,
        "DEPENDENCY_UPDATES_STATE": os.path.join(tmp, "state"),
        "DEPENDENCY_UPDATES_GIT_OPERATOR": os.path.join(stubs, "git-operator"),
        "DEPENDENCY_UPDATES_YQ": shutil.which("yq"), "DEPENDENCY_UPDATES_POLL": "0.05",
    }
    env.update(env_extra or {})
    p = subprocess.run([BIN, *args], input=stdin, capture_output=True, text=True, env=env)
    calls = [json.loads(line) for line in open(log_path)]
    return p, calls


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        failures.append(name)
        print(f"     {detail}")


def tools(calls, name):
    return [c for c in calls if c["tool"] == name]


# -- event -------------------------------------------------------------------------------
p, calls = run(["event"], BASE, json.dumps({"REPO": REPO, "BRANCH": "renovate/foo"}))
check("event queues a listed repository's Renovate branch",
      p.returncode == 0 and json.loads(tools(calls, "dagu")[0]["stdin"]) == {"REPO": REPO}, p.stderr)
for label, ev in (("another branch", {"REPO": REPO, "BRANCH": "main"}),
                  ("an unlisted repository", {"REPO": "wyrd-company/other", "BRANCH": "renovate/foo"})):
    p, calls = run(["event"], BASE, json.dumps(ev))
    check(f"event ignores {label}", p.returncode == 0 and not tools(calls, "dagu"), calls)
p, calls = run(["event"], BASE, json.dumps({"REPO": REPO, "BRANCH": "renovate/foo"}),
               {"DEPENDENCY_UPDATES_CONFIG": os.path.join(tmp, "missing.yml")})
check("event does nothing without a config", p.returncode == 0 and not calls, calls)

# -- handle ------------------------------------------------------------------------------
p, calls = run(["handle", REPO], BASE)
start = tools(calls, "t3-thread-start")
check("handle reviews the lowest-numbered ready update",
      p.returncode == 0 and len(start) == 1 and any(f"{REPO}#5" in a for a in start[0]["args"]), p.stdout + p.stderr)
check("the first message names the skill and the reviewer role",
      start and "SKILL.md" in start[0]["stdin"] and "You are its reviewer" in start[0]["stdin"], start)
check("the reviewer is terra at high effort",
      start and start[0]["args"][start[0]["args"].index("--model") + 1] == "gpt-6.1-terra"
      and "reasoningEffort=high" in start[0]["args"], start)
op = tools(calls, "git-operator")
check("the workflow registers the configured operator for the thread",
      op and op[0]["args"] == ["set", "someone"] and op[0]["thread"] == "thread-1"
      and op[0]["operator_env"] is None, op)
check("it waits for the thread", len(tools(calls, "t3-thread-wait")) == 1, calls)
check("it queues the repository again for the other update", len(tools(calls, "dagu")) == 1, calls)

p, calls = run(["handle", REPO], BASE)
start = tools(calls, "t3-thread-start")
check("a reviewed head is not reviewed again; the next update is",
      len(start) == 1 and any(f"{REPO}#7" in a for a in start[0]["args"]) and not tools(calls, "dagu"), start)

moved = copy.deepcopy(BASE)
moved["prs"][REPO][1]["headRefOid"] = C
p, calls = run(["handle", REPO], moved)
start = tools(calls, "t3-thread-start")
check("a new head messages the thread as a new head",
      len(start) == 1 and "new head" in start[0]["stdin"] and "--send-message-if-exists" in start[0]["args"], start)

p, calls = run(["handle", REPO], moved)
check("with every head reviewed, nothing starts", "nothing ready" in p.stdout and not tools(calls, "t3-thread-start"), p.stdout)

shutil.rmtree(os.path.join(tmp, "state"))
pending = copy.deepcopy(BASE)
pending["checks"][f"{REPO}#5"] = ["pass", "pending"]
pending["checks"][f"{REPO}#7"] = None
pending["commit_date"] = NOW
p, calls = run(["handle", REPO], pending)
check("pending checks, and no checks on a new head, are not ready",
      "nothing ready" in p.stdout and not tools(calls, "t3-thread-start"), p.stdout + p.stderr)
pending["commit_date"] = OLD
p, calls = run(["handle", REPO], pending)
start = tools(calls, "t3-thread-start")
check("an old head with no checks is ready: the repository has no CI",
      len(start) == 1 and any(f"{REPO}#7" in a for a in start[0]["args"]), p.stdout + p.stderr)

p, calls = run(["handle", "wyrd-company/other"], BASE)
check("handle ignores an unlisted repository", p.returncode == 0 and not calls, calls)

# -- catch-up ----------------------------------------------------------------------------
p, calls = run(["catch-up"], BASE)
check("catch-up queues each listed repository with an open update",
      p.returncode == 0 and [json.loads(c["stdin"]) for c in tools(calls, "dagu")] == [{"REPO": REPO}], calls)

# -- merge -------------------------------------------------------------------------------
URL = f"https://github.com/{REPO}/pull/5"


def merge(fixture, head=A):
    p, calls = run(["merge", URL, head], fixture)
    return p.returncode, p.stdout, calls


ok_fx = copy.deepcopy(BASE)
ok_fx["checks"][f"{REPO}#5"] = ["pass", "skipping"]
code, out, calls = merge(ok_fx)
patch = [c for c in tools(calls, "gh") if "PATCH" in c["args"]]
check("an approved, green update merges by fast-forward",
      code == 0 and out.startswith("merged") and patch and "force=false" in patch[0]["args"]
      and patch[0]["args"][3] == f"repos/{REPO}/git/refs/heads/main", out)

cases = [
    ("a failed check refuses", lambda f: f["checks"].__setitem__(f"{REPO}#5", ["fail"]), 4, "refused"),
    ("a pending check refuses", lambda f: f["checks"].__setitem__(f"{REPO}#5", ["pending"]), 4, "refused"),
    ("another author refuses", lambda f: f["pull"]["user"].__setitem__("login", "someone"), 4, "refused"),
    ("a moved head is moved", lambda f: f["pull"]["head"].__setitem__("sha", C), 3, "moved"),
    ("a moved base is moved", lambda f: f.__setitem__("compare", "diverged"), 3, "moved"),
    ("a lost fast-forward race is moved", lambda f: f.__setitem__("patch", "notff"), 3, "moved"),
    ("an approval of another head refuses", lambda f: f["reviews"][0].__setitem__("commit_id", B), 4, "refused"),
    ("an approval from another identity refuses",
     lambda f: f["reviews"][0]["user"].__setitem__("login", "wyrd-automation[bot]"), 4, "refused"),
    ("a later request for changes refuses", lambda f: f["reviews"].append(
        {"user": {"login": "wyrd-codex[bot]"}, "state": "CHANGES_REQUESTED", "commit_id": A,
         "submitted_at": "2026-02-01T00:00:00Z"}), 4, "refused"),
]
for label, mutate, want_code, want in cases:
    fx = copy.deepcopy(ok_fx)
    mutate(fx)
    code, out, calls = merge(fx)
    pushed = [c for c in tools(calls, "gh") if "PATCH" in c["args"]]
    check(label, code == want_code and out.startswith(want)
          and (not pushed or label.startswith("a lost")), f"{code} {out}")

code, out, calls = merge(ok_fx, head="abc")
check("merge needs a full head", code == 1 and not calls, out)
p, calls = run(["merge-run", URL, A], ok_fx)
check("merge-run refuses outside the merge workflow", p.returncode == 1 and not calls, p.stderr)

shutil.rmtree(tmp)
print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
