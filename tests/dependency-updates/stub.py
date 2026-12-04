#!/usr/bin/env python3
"""One stub for gh, dagu, t3-thread-start, t3-thread-wait and git-operator, chosen by the
name it is called as. It answers from $DU_FIXTURE and logs each call to $DU_LOG."""
import json
import os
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


repo = os.environ.get("GH_REPO", "")
if name == "gh":
    if args[:2] == ["pr", "list"]:
        out(fx["prs"].get(repo, []))
    if args[:2] == ["pr", "checks"]:
        buckets = fx["checks"].get(f"{repo}#{args[2]}")
        if buckets is None:
            print("no checks reported on the 'x' branch", file=sys.stderr)
            sys.exit(1)
        out([{"name": f"c{i}", "bucket": b} for i, b in enumerate(buckets)])
    if args[0] == "api":
        path = next(a for a in args[1:] if a.startswith("repos/"))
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
            out(fx["pull"])
    sys.exit(f"stub gh: unexpected {args}")
if name == "dagu":
    if args[-1].endswith("dependency-updates-merge.yml"):
        # Run the merge workflow's step as Dagu would: with the automation identity
        import subprocess
        params = json.loads(stdin)
        run_id = args[args.index("--run-id") + 1]
        env = dict(os.environ, GIT_OPERATOR="automation", DAG_RUN_ID=run_id)
        subprocess.run([os.environ["DU_BIN"], "merge-run", params["URL"], params["HEAD"]], env=env)
    sys.exit(0)
if name == "t3-thread-start":
    out(f"THREAD_ID={fx['thread']}\nLINK=t3://thread/{fx['thread']}\nCREATED=true")
if name == "t3-thread-wait":
    out("STATUS=completed")
if name == "git-operator":
    out("This thread now commits as " + args[-1])
sys.exit(f"stub: unknown tool {name}")
