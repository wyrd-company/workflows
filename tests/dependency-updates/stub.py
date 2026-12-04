#!/usr/bin/env python3
"""One stub for gh, dagu, t3-thread-start, t3-thread-wait and git-operator, chosen by the
name it is called as. It answers from $DU_FIXTURE and logs each call to $DU_LOG."""
import json
import os
import subprocess
import sys

name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
fx = json.load(open(os.environ["DU_FIXTURE"]))
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(os.environ["DU_LOG"], "a") as log:
    print(json.dumps({"tool": name, "args": args, "stdin": stdin,
                      "repo": os.environ.get("GH_REPO"), "thread": os.environ.get("T3CODE_THREAD_ID"),
                      "operator_env": os.environ.get("GIT_OPERATOR")}), file=log)


def out(value):
    print(value if isinstance(value, str) else json.dumps(value))
    sys.exit(0)


def counter(key):
    """How many times this key was asked for before, kept beside the log."""
    path = os.environ["DU_LOG"] + "." + key
    n = int(open(path).read()) if os.path.exists(path) else 0
    open(path, "w").write(str(n + 1))
    return n


RUN = {"pass": ("completed", "success"), "fail": ("completed", "failure"),
       "skipping": ("completed", "skipped"), "pending": ("in_progress", None)}
repo = os.environ.get("GH_REPO", "")
if name == "gh":
    if args[:2] == ["pr", "list"]:
        out(fx["prs"].get(repo, []))
    if args[0] == "api":
        path = next(a for a in args[1:] if a.startswith("repos/"))
        if "/check-runs" in path:
            sha = path.split("/commits/")[1].split("/")[0]
            buckets = fx["checks"].get(sha) or []
            out([{"check_runs": [{"status": RUN[b][0], "conclusion": RUN[b][1]} for b in buckets]}])
        if path.split("?")[0].endswith("/status"):
            state = fx.get("status")  # GitHub's aggregate; absent means no contexts
            out({"total_count": 1 if state else 0, "state": state or "pending", "statuses": []})
        if "/commits/" in path:
            out(fx["commit_date"])
        if path.endswith("/reviews"):
            out([fx["reviews"]])
        if "/compare/" in path:
            out({"status": fx["compare"]})
        if "/git/refs/" in path:
            if fx["patch"] == "ok":
                out({"object": {"sha": args[-3][4:]}})
            print('{"message":"Update is not a fast forward","status":"422"}')
            sys.exit(1)
        if "/pulls/" in path:
            seq = fx.get("pull_seq")
            out(seq[min(counter("pull"), len(seq) - 1)] if seq else fx["pull"])
    sys.exit(f"stub gh: unexpected {args}")
if name == "dagu":
    if args[-1].endswith("dependency-updates-merge.yml"):
        # Run the merge workflow's step as Dagu would: with the automation identity
        params = json.loads(stdin)
        run_id = args[args.index("--run-id") + 1]
        env = dict(os.environ, GIT_OPERATOR="automation", DAG_RUN_ID=run_id)
        subprocess.run([os.environ["DU_BIN"], "merge-run", params["URL"], params["HEAD"]], env=env)
    sys.exit(0)
if name == "t3-thread-start":
    tid = args[args.index("--thread-id") + 1] if "--thread-id" in args else fx["thread"]
    out(f"THREAD_ID={tid}\nLINK=t3://thread/{tid}\nCREATED=true")
if name == "t3-thread-wait":
    result = fx.get("wait", "ok")
    if result == "ok":
        out("STATUS=completed")
    print(f"thread {args[0]} " + ("ended failed: boom" if result == "ended" else "still running after 1s"),
          file=sys.stderr)
    sys.exit(1)
if name == "git-operator":
    if fx.get("operator_fails"):
        print("git operator: unknown operator", file=sys.stderr)
        sys.exit(2)
    out("This thread now commits as " + args[-1])
sys.exit(f"stub: unknown tool {name}")
