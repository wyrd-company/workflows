#!/usr/bin/env -S python3 -I
"""Exercises bin/memory-delete against temporary repositories: a remote standing in for wyrd-company/memory, a bare
clone with a project worktree and a vault clone standing in for a workspace's stores, and a writer in another
workspace. The guard, `lifecycle.py may-delete`, is the stub in stubs/uv unless MEMORY_DELETE_KAIZEN names a Kaizen
checkout, when the cases of RealGuard run the real one at that checkout's HEAD. git is wrapped (stubs/git) to inject
faults. No network, and no real memory store is read or changed.

Usage: tests/memory-delete/test.py [-v] [Case.test_name ...]
  MEMORY_DELETE_MODEL_SEEDS   histories the model test generates [60]
  MEMORY_DELETE_KEEP_TMP=1    keep the scratch folder and print where it is
"""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(ROOT, "bin", "memory-delete")
STUBS = os.path.join(HERE, "stubs")
STUB_GIT, STUB_GUARD = os.path.join(STUBS, "git"), os.path.join(STUBS, "guard")


def find_real_git():
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(folder, "git")
        if folder in (STUB_GIT, STUB_GUARD) or not os.access(candidate, os.X_OK):
            continue
        with open(candidate, "rb") as handle:
            if b"git shim" in handle.read(512):
                continue
        return candidate
    raise SystemExit("no real git on PATH")


REAL_GIT = find_real_git()
TMP = tempfile.mkdtemp(prefix="memory-delete-test.")
if os.environ.get("MEMORY_DELETE_KEEP_TMP") == "1":
    print(f"keeping {TMP}", file=sys.stderr)
else:
    import atexit
    atexit.register(shutil.rmtree, TMP, True)

BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MEMORY_", "XDG_"))
            and k not in ("OPERATOR", "VAULT_PATH", "T3CODE_THREAD_ID")}
BASE_ENV.update(PATH=os.pathsep.join([STUB_GIT, STUB_GUARD, os.environ["PATH"]]), REAL_GIT=REAL_GIT, GIT_CONFIG_GLOBAL="/dev/null",
                GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.com",
                GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.com")
BRANCH = "ws/proj"
RUN = "2026-12-06.1"
NOTE = "the-note-under-delete-0000000a"
DIR = ".mnemonic/notes"


def g(cwd, *args, check=True, env=None):
    proc = subprocess.run([REAL_GIT, "-C", cwd, *args], capture_output=True, env=dict(BASE_ENV, **(env or {})))
    if check and proc.returncode:
        raise AssertionError(f"git {args}: {proc.stderr.decode()}")
    if proc.returncode:
        return None
    return proc.stdout.decode().strip()


def note(note_id, title=None, related=(), body=None, related_form="block"):
    """A note as mnemonic writes it, from its parts: the oracle builds expected bytes from these, not from the tool."""
    title = title or f"Title of {note_id}"
    text = f"---\ntitle: {title}\ntags:\n  - observation\nlifecycle: permanent\n" \
           "createdAt: '2026-12-01T00:00:00.000Z'\nupdatedAt: '2026-12-01T00:00:00.000Z'\nalwaysLoad: false\n" \
           "project: github-com-wyrd-company-memory\nprojectName: memory\n"
    if related and related_form == "block":
        text += "relatedTo:\n" + "".join(f"  - id: {r}\n    type: related-to\n" for r in related)
    elif related and related_form == "flow":
        text += "relatedTo: [" + ", ".join(f"{{id: {r}, type: related-to}}" for r in related) + "]\n"
    text += f"memoryVersion: 1\n---\n{body or 'Body of ' + note_id}\n"
    return text.encode()


class World:
    """A remote, a bare clone with a worktree on BRANCH (the store), a vault clone of main, a writer, a Kaizen dir."""

    def __init__(self, notes, branch=BRANCH, layout=DIR):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.branch, self.layout = branch, layout
        self.remote = os.path.join(self.root, "remote.git")
        g(self.root, "init", "-q", "--bare", "-b", "main", self.remote)
        seed = os.path.join(self.root, "seed")
        g(self.root, "init", "-q", "-b", "main", seed)
        self.write(seed, {"README.md": b"vault\n"})
        g(seed, "add", "-A")
        g(seed, "commit", "-qm", "init")
        g(seed, "switch", "-qc", branch)
        self.write(seed, {f"{layout}/{k}.md": v for k, v in notes.items()})
        g(seed, "add", "-A", "-f")
        g(seed, "commit", "-qm", "remember: notes")
        g(seed, "push", "-q", self.remote, "main", branch)
        shutil.rmtree(seed)
        self.bare = os.path.join(self.root, "memory.git")
        g(self.root, "clone", "-q", "--bare", self.remote, self.bare)
        g(self.bare, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        g(self.bare, "fetch", "-q", "origin")
        self.store = os.path.join(self.root, "store")
        g(self.bare, "worktree", "add", "-q", self.store, branch)
        g(self.store, "branch", "-q", "--set-upstream-to", f"origin/{branch}")
        self.vault = os.path.join(self.root, "vault")
        g(self.root, "clone", "-q", "-b", "main", self.remote, self.vault)
        self.writer = os.path.join(self.root, "writer")
        g(self.root, "clone", "-q", "-b", branch, self.remote, self.writer)
        self.kaizen = os.path.join(self.root, "kaizen")
        os.makedirs(os.path.join(self.kaizen, "records", "nightly-memory"))
        self.commit = "c" * 40
        self.state = os.path.join(self.root, "state")
        self.faults = os.path.join(self.root, "faults.json")
        self.guard_log = os.path.join(self.root, "guard.log")
        self.git_log = os.path.join(self.root, "git.log")
        self.blob = self.remote_blob(NOTE)

    @staticmethod
    def write(top, files):
        for path, data in files.items():
            full = os.path.join(top, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as handle:
                handle.write(data)

    def path(self, note_id):
        return f"{self.layout}/{note_id}.md"

    def key(self, blob=None, run=RUN, note_id=NOTE):
        return f"delete/{self.branch}/{note_id}/{blob or self.blob}/{run}"

    def tip(self):
        return g(self.remote, "rev-parse", f"refs/heads/{self.branch}")

    def remote_blob(self, note_id, ref=None):
        out = g(self.remote, "ls-tree", ref or f"refs/heads/{self.branch}", "--", self.path(note_id))
        return out.split()[2] if out else None

    def remote_file(self, path, ref=None):
        proc = subprocess.run([REAL_GIT, "-C", self.remote, "cat-file", "blob", f"{ref or 'refs/heads/' + self.branch}:{path}"],
                              capture_output=True)
        return proc.stdout if proc.returncode == 0 else None

    def writer_commit(self, files, message="remember: a writer's note", delete=()):
        g(self.writer, "pull", "-q", "--rebase", "origin", self.branch)
        self.write(self.writer, files)
        for path in delete:
            g(self.writer, "rm", "-q", path)
        g(self.writer, "add", "-A", "-f")
        g(self.writer, "commit", "-q", "--allow-empty", "-m", message)
        g(self.writer, "push", "-q", "origin", f"HEAD:{self.branch}")

    def race_command(self, files, message="remember: racing writer"):
        """A command, for a `before` fault, with which the writer pushes `files` while the tool runs."""
        spec = os.path.join(self.root, f"race-{random.getrandbits(32)}.json")
        with open(spec, "w") as handle:
            json.dump({k: v.decode() for k, v in files.items()}, handle)
        script = ("import json,os,subprocess as s,sys\n"
                  "w,spec,b,m=sys.argv[1:5]\ng=os.environ['REAL_GIT']\n"
                  "s.run([g,'-C',w,'pull','-q','--rebase','origin',b],check=True)\n"
                  "for p,t in json.load(open(spec)).items():\n"
                  "    os.makedirs(os.path.dirname(os.path.join(w,p)),exist_ok=True); open(os.path.join(w,p),'w').write(t)\n"
                  "s.run([g,'-C',w,'add','-A','-f'],check=True)\n"
                  "s.run([g,'-C',w,'commit','-qm',m],check=True)\n"
                  "s.run([g,'-C',w,'push','-q','origin','HEAD:'+b],check=True)\n")
        return [sys.executable, "-I", "-c", script, self.writer, spec, self.branch, message]

    def store_commit(self, files, message="remember: the store's own note", delete=()):
        self.write(self.store, files)
        for path in delete:
            g(self.store, "rm", "-q", path)
        if files:
            g(self.store, "add", "-f", "--", *files)
        g(self.store, "commit", "-qm", message, "--", *files, *delete)

    def faults_set(self, rules):
        with open(self.faults, "w") as handle:
            json.dump(rules, handle)

    def run(self, key=None, extra=(), env=None, store=True, argv=None):
        args = [TOOL, key or self.key(), "--kaizen", self.kaizen, "--commit", self.commit]
        if argv is not None:
            args, store = [TOOL, *argv], False
        if store:
            args += ["--store", self.store if store is True else store]
        full = dict(BASE_ENV, GIT_FAULTS=self.faults, GUARD_LOG=self.guard_log, GIT_LOG=self.git_log,
                    MEMORY_DELETE_STATE=self.state, MEMORY_PUSH_LOCK=os.path.join(self.root, "memory-push.lock"),
                    MEMORY_DELETE_NOTIFY=os.path.join(STUBS, "notify"), NOTIFY_LOG=os.path.join(self.root, "notify.log"),
                    MEMORY_DELETE_LOCK_WAIT="2", MEMORY_PUSH_BARE=self.bare, MEMORY_PUSH_VAULT=self.vault,
                    HOME=self.root, **(env or {}))
        proc = subprocess.run([*args, *extra], capture_output=True, env=full, timeout=300)
        try:
            reply = json.loads(proc.stdout)
        except ValueError:
            reply = None
        return proc.returncode, reply, proc.stderr.decode()

    def notices(self):
        path = os.path.join(self.root, "notify.log")
        return open(path).read().splitlines() if os.path.exists(path) else []

    def key_commits(self, key):
        log = g(self.remote, "log", "--format=%H%x1f%(trailers:key=Kaizen-Action,valueonly)%x1e", f"refs/heads/{self.branch}")
        return [r.split("\x1f")[0].strip() for r in log.split("\x1e") if key in r.split("\x1f")[-1]]


def basic(related_form="block"):
    return World({NOTE: note(NOTE), "related-one-0000000b": note("related-one-0000000b", related=[NOTE], related_form=related_form),
                  "related-two-0000000c": note("related-two-0000000c", related=["other-0000000d", NOTE, "more-0000000e"],
                                               related_form=related_form),
                  "other-0000000d": note("other-0000000d", related=["related-one-0000000b"])})


class Deletes(unittest.TestCase):
    def test_deletes_the_note_and_each_relation_naming_it(self):
        w = basic()
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["decision"], "deleted")
        self.assertIsNone(w.remote_blob(NOTE))
        commit = w.tip()
        self.assertEqual(reply["commit"], commit)
        self.assertEqual(g(w.remote, "rev-parse", f"{commit}^"), before)
        self.assertEqual(w.remote_file(w.path("related-one-0000000b")), note("related-one-0000000b"))
        self.assertEqual(w.remote_file(w.path("related-two-0000000c")),
                         note("related-two-0000000c", related=["other-0000000d", "more-0000000e"]))
        self.assertEqual(w.remote_file(w.path("other-0000000d")), note("other-0000000d", related=["related-one-0000000b"]))
        message = g(w.remote, "log", "-1", "--format=%B", commit)
        self.assertTrue(message.startswith(f"forget: Title of {NOTE}\n"))
        trailers = g(w.remote, "log", "-1", "--format=%(trailers:only,unfold)", commit).splitlines()
        self.assertEqual(trailers, [f"Kaizen-Delete: {NOTE}", f"Kaizen-Run: {RUN}", f"Kaizen-Action: {w.key()}"])
        self.assertEqual(reply["related"], [w.path("related-one-0000000b"), w.path("related-two-0000000c")])
        # Step 7: the store is at the new head, the note gone from its work tree
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), commit)
        self.assertFalse(os.path.exists(os.path.join(w.store, w.path(NOTE))))
        self.assertEqual(reply["store-update"]["state"], "updated")
        self.assertEqual(g(w.store, "status", "--porcelain"), "")
        # Never forced: no push in the log carries a force
        pushes = [line for line in open(w.git_log) if " push " in line]
        self.assertTrue(pushes)
        self.assertFalse([p for p in pushes if "--force" in p or " +" in p or "-f " in p])

    def test_plumbing_matches_a_worktree_delete_byte_for_byte(self):
        # The design says step 5 works in a throwaway worktree; the tool uses a temporary index. The same delete
        # made by hand in a checked-out worktree (git rm, the related notes written from their parts) gives the same tree.
        w = basic()
        tip = w.tip()
        hand = os.path.join(w.root, "hand")
        g(w.root, "clone", "-q", "-b", w.branch, w.remote, hand)
        g(hand, "rm", "-q", w.path(NOTE))
        w.write(hand, {w.path("related-one-0000000b"): note("related-one-0000000b"),
                       w.path("related-two-0000000c"): note("related-two-0000000c", related=["other-0000000d", "more-0000000e"])})
        g(hand, "add", "-A", "-f")
        g(hand, "commit", "-qm", "by hand")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(g(w.remote, "rev-parse", f"{w.tip()}^{{tree}}"), g(hand, "rev-parse", "HEAD^{tree}"))
        self.assertEqual(g(w.remote, "rev-parse", f"{w.tip()}^"), tip)

    def test_vault_layout_and_discovery(self):
        w = World({NOTE: note(NOTE), "rel-0000000b": note("rel-0000000b", related=[NOTE])}, layout="notes")
        code, reply, err = w.run(store=False)
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["store"], os.path.realpath(w.store))
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertEqual(w.remote_file("notes/rel-0000000b.md"), note("rel-0000000b"))

    def test_flow_list_relations(self):
        w = basic(related_form="flow")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(w.remote_file(w.path("related-one-0000000b")), note("related-one-0000000b"))
        self.assertEqual(w.remote_file(w.path("related-two-0000000c")),
                         note("related-two-0000000c", related=["other-0000000d", "more-0000000e"], related_form="flow"))

    def test_folded_title(self):
        w = World({NOTE: note(NOTE, title=">-\n  A title folded\n  over two lines")})
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(g(w.remote, "log", "-1", "--format=%s", w.tip()), "forget: A title folded over two lines")

    def test_mirror_store(self):
        w = basic()
        mirror = os.path.join(w.root, "mirror.git")
        g(w.root, "clone", "-q", "--mirror", w.remote, mirror)
        code, reply, err = w.run(store=mirror)
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(g(mirror, "rev-parse", f"refs/heads/{w.branch}"), w.tip())
        self.assertIsNone(w.remote_blob(NOTE))

    def test_a_bare_clone_that_is_not_a_mirror_is_refused(self):
        w = basic()
        code, reply, err = w.run(store=w.bare)
        self.assertEqual(code, 2, (reply, err))
        self.assertEqual(w.remote_blob(NOTE), w.blob)


class Receipt(unittest.TestCase):
    def test_a_commit_carrying_the_key_is_found_and_nothing_is_pushed(self):
        w = basic()
        w.writer_commit({"x": b"x\n"}, message=f"forget: earlier\n\nKaizen-Action: {w.key()}")
        tip = w.tip()
        code, reply, err = w.run()
        self.assertEqual(code, 10, (reply, err))
        self.assertEqual(reply["decision"], "found")
        self.assertEqual(reply["commit"], tip)
        self.assertEqual(w.tip(), tip)
        log = [json.loads(line) for line in open(w.guard_log)]
        self.assertEqual(log[-1]["--found"], tip)

    def test_an_act_with_a_receipt_in_hand_is_an_error(self):
        w = basic()
        w.writer_commit({"x": b"x\n"}, message=f"forget: earlier\n\nKaizen-Action: {w.key()}")
        tip = w.tip()
        with open(os.path.join(w.root, "g.json"), "w") as handle:
            json.dump({"code": 0, "reply": {"decision": "act", "receipt": None}}, handle)
        code, reply, err = w.run(env={"GUARD_REPLY": os.path.join(w.root, "g.json")})
        self.assertEqual((code, reply["step"]), (1, 3), (reply, err))
        self.assertEqual(w.tip(), tip)

    def test_killed_after_its_push_the_next_run_finds_its_commit(self):
        w = basic()
        w.faults_set([{"match": " push ", "action": "kill-after"}])
        code, reply, err = w.run()
        self.assertEqual(code, -9, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)
        self.assertNotEqual(g(w.store, "rev-parse", "HEAD"), w.tip())   # step 7 never ran
        code, reply, err = w.run()
        self.assertEqual(code, 10, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)
        self.assertEqual(reply["store-update"]["state"], "updated")
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), w.tip())

    def test_a_push_that_fails_without_an_answer_is_tried_again(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "fail", "code": 128,
                       "message": "fatal: the remote end hung up unexpectedly"}])
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["attempts"], 2)
        self.assertEqual(len(w.key_commits(w.key())), 1)

    def test_a_push_without_an_answer_every_time_is_not_knowable(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "fail", "times": 9, "message": "fatal: timed out"}])
        code, reply, err = w.run(env={"MEMORY_DELETE_ATTEMPTS": "2"})
        self.assertEqual((code, reply["step"], reply["count"]), (11, 6, 1), (reply, err))
        self.assertIn("unknown", reply["why"])
        self.assertEqual(w.tip(), before)

    def test_a_push_that_lands_but_hangs_is_found_by_the_next_run(self):
        w = basic()
        # The push lands on GitHub, and the tool never hears back: killed at its timeout, the next run finds it
        w.faults_set([{"match": " push --porcelain", "action": "kill-after"}])
        w.run()
        code, reply, err = w.run()
        self.assertEqual(code, 10, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)


class Refusals(unittest.TestCase):
    def assertRefused(self, w, code, reply, err, exit_code, step, before):
        self.assertEqual(code, exit_code, (reply, err))
        self.assertEqual(reply["step"], step, reply)
        self.assertEqual(w.tip(), before, "nothing may be pushed")
        self.assertEqual(w.remote_blob(NOTE), w.blob)

    def test_step_2_blob_changed_is_terminal(self):
        w = basic()
        w.writer_commit({w.path(NOTE): note(NOTE, body="changed after its verdict")})
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["refusal"], reply["terminal"]), (12, "blob-changed", True), (reply, err))
        self.assertEqual(reply["step"], 2)
        self.assertEqual(w.tip(), before)

    def test_step_2_note_absent_is_passed_as_absent(self):
        w = basic()
        w.writer_commit({}, delete=[w.path(NOTE)])
        code, reply, err = w.run()
        self.assertEqual(code, 12, (reply, err))
        self.assertEqual(json.loads(open(w.guard_log).read().splitlines()[-1])["--head-blob"], "absent")

    def test_step_2_branch_gone_from_github(self):
        w = basic()
        g(w.remote, "update-ref", "-d", f"refs/heads/{w.branch}")
        code, reply, err = w.run()
        self.assertEqual(code, 12, (reply, err))
        self.assertEqual(json.loads(open(w.guard_log).read().splitlines()[-1])["--head-blob"], "absent")

    def test_step_3_guard_refusals(self):
        for refusal, step in (("kept-on-purpose", 3), ("superseded", 3)):
            with self.subTest(refusal=refusal):
                w = basic()
                before = w.tip()
                with open(os.path.join(w.root, "g.json"), "w") as handle:
                    json.dump({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": step,
                                                     "refusal": refusal, "why": refusal}}, handle)
                code, reply, err = w.run(env={"GUARD_REPLY": os.path.join(w.root, "g.json")})
                self.assertRefused(w, code, reply, err, 12, step, before)
                self.assertEqual(reply["refusal"], refusal)
                self.assertTrue(reply["terminal"])

    def test_step_3_recoverable_guard_refusal(self):
        w = basic()
        before = w.tip()
        with open(os.path.join(w.root, "g.json"), "w") as handle:
            json.dump({"code": 11, "reply": {"decision": "refuse", "step": 3, "holds": ["pull-request/kaizen/1"],
                                             "why": "held"}}, handle)
        code, reply, err = w.run(env={"GUARD_REPLY": os.path.join(w.root, "g.json")})
        self.assertRefused(w, code, reply, err, 11, 3, before)
        self.assertFalse(reply["terminal"])
        self.assertEqual(reply["guard"]["holds"], ["pull-request/kaizen/1"])
        self.assertEqual(reply["count"], 1)

    def test_guard_invalid_and_out_of_contract(self):
        cases = [({"code": 2, "reply": {"decision": "invalid", "why": "bad record"}}, 2),
                 ({"raw": "not json", "code": 0}, 1),
                 ({"code": 0, "reply": {"decision": "refuse"}}, 1),
                 ({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 3, "refusal": "blob-changed"}}, 1),
                 ({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 2, "refusal": "made-up"}}, 1),
                 ({"code": 0, "reply": {"key": "delete/ws/proj/x-00000000/" + "a" * 40 + "/" + RUN}}, 1),
                 ({"code": 0, "reply": {"kaizen": {"dir": "/", "commit": "d" * 40}}}, 1),
                 ({"code": 10, "reply": {"decision": "found", "receipt": "HEAD"}}, 1),
                 ({"code": 11, "reply": {"decision": "refuse", "terminal": "no"}}, 1),
                 ({"code": 0, "reply": {"step": True}}, 1),
                 ({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 2, "refusal": ["blob-changed"]}}, 1),
                 ({"code": 127}, 1),
                 ({"code": 1, "raw": "Traceback"}, 1)]
        for override, exit_code in cases:
            with self.subTest(override=override):
                w = basic()
                before = w.tip()
                with open(os.path.join(w.root, "g.json"), "w") as handle:
                    json.dump(override, handle)
                code, reply, err = w.run(env={"GUARD_REPLY": os.path.join(w.root, "g.json")})
                self.assertEqual(code, exit_code, (reply, err))
                self.assertEqual(w.tip(), before)
                self.assertEqual(reply["step"], 3)

    def test_step_4_pending_work(self):
        r1 = "related-one-0000000b"
        cases = {
            "unpublished commit to the note": lambda w: w.store_commit({w.path(NOTE): note(NOTE, body="local edit")}),
            "unpublished commit to a related note": lambda w: w.store_commit({w.path(r1): note(r1, related=[NOTE], body="x")}),
            "unpublished commit relating a new note": lambda w: w.store_commit({w.path("new-0000000f"): note("new-0000000f", related=[NOTE])}),
            "unpublished commit deleting the note": lambda w: w.store_commit({}, delete=[w.path(NOTE)]),
            "uncommitted edit to the note": lambda w: w.write(w.store, {w.path(NOTE): note(NOTE, body="unstaged")}),
            "uncommitted edit to a related note": lambda w: w.write(w.store, {w.path(r1): note(r1, related=[NOTE], body="y")}),
            "staged edit to a related note": lambda w: (w.write(w.store, {w.path(r1): note(r1, related=[NOTE], body="z")}),
                                                         g(w.store, "add", "-f", w.path(r1))),
            "untracked note relating it": lambda w: w.write(w.store, {w.path("new-0000000f"): note("new-0000000f", related=[NOTE])}),
            "unrelated note gaining a relation": lambda w: w.write(w.store, {w.path("other-0000000d"): note("other-0000000d", related=[NOTE])}),
        }
        for name, make in cases.items():
            with self.subTest(name):
                w = basic()
                make(w)
                before = w.tip()
                head = g(w.store, "rev-parse", "HEAD")
                status = g(w.store, "status", "--porcelain")
                code, reply, err = w.run()
                self.assertRefused(w, code, reply, err, 11, 4, before)
                self.assertTrue(reply["pending"])
                self.assertEqual(g(w.store, "rev-parse", "HEAD"), head)
                self.assertEqual(g(w.store, "status", "--porcelain"), status)
                self.assertIsNone(reply["count"] or None)   # neutral: no count added

    def test_step_4_pending_work_elsewhere_does_not_refuse(self):
        w = basic()
        w.store_commit({w.path("own-00000001"): note("own-00000001")})
        w.write(w.store, {w.path("other-0000000d"): note("other-0000000d", related=["related-one-0000000b"], body="mid-write")})
        g(w.store, "add", "-f", w.path("other-0000000d"))
        w.write(w.store, {w.path("draft-00000002"): note("draft-00000002")})
        own = g(w.store, "rev-parse", "HEAD")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        # Step 7 rebased the store's own commit onto the delete and kept every uncommitted file
        self.assertEqual(reply["store-update"]["state"], "updated")
        self.assertEqual(g(w.store, "rev-parse", "HEAD^"), w.tip())
        self.assertEqual(g(w.store, "log", "-1", "--format=%s"), "remember: the store's own note")
        self.assertNotEqual(g(w.store, "rev-parse", "HEAD"), own)
        self.assertEqual(open(os.path.join(w.store, w.path("other-0000000d")), "rb").read(),
                         note("other-0000000d", related=["related-one-0000000b"], body="mid-write"))
        self.assertTrue(os.path.exists(os.path.join(w.store, w.path("draft-00000002"))))
        self.assertIn(f"M  {w.path('other-0000000d')}", g(w.store, "status", "--porcelain").splitlines())
        self.assertFalse(os.path.exists(os.path.join(w.store, w.path(NOTE))))
        self.assertEqual(g(w.store, "rev-list", "--count", f"origin/{w.branch}..HEAD"), "1")   # not pushed by step 7

    def test_step_7_conflict_leaves_the_store_and_the_result(self):
        w = basic()
        w.store_commit({"shared.txt": b"store\n"})
        w.writer_commit({"shared.txt": b"writer\n"})
        head = g(w.store, "rev-parse", "HEAD")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["store-update"]["state"], "failed")
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), head)
        self.assertEqual(g(w.store, "worktree", "list", "--porcelain").count("worktree "), 2)

    def test_step_6_the_branch_moved_and_the_blob_is_checked_again(self):
        w = basic()
        # A writer pushes an unrelated note just before the tool's first push: GitHub refuses, the tool starts again
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003")})}])
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["attempts"], 2)
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertIsNotNone(w.remote_blob("racer-00000003"))
        self.assertEqual(len([line for line in open(w.guard_log)]), 2)

    def test_step_6_the_branch_moved_and_the_note_changed(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path(NOTE): note(NOTE, body="rewritten while the tool ran")})}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["refusal"], reply["attempts"]), (12, "blob-changed", 2), (reply, err))
        self.assertNotEqual(w.remote_blob(NOTE), None)
        self.assertEqual(w.key_commits(w.key()), [])

    def test_step_6_the_branch_keeps_moving(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003", body=str(i))})}
                      for i in range(3)])
        code, reply, err = w.run(env={"MEMORY_DELETE_ATTEMPTS": "3"})
        self.assertEqual((code, reply["step"], reply["attempts"]), (11, 6, 3), (reply, err))
        self.assertEqual(reply["count"], 1)
        self.assertEqual(w.key_commits(w.key()), [])
        self.assertEqual(len(open(w.guard_log).read().splitlines()), 3)

    def test_step_6_github_refuses_for_another_reason(self):
        w = basic()
        hook = os.path.join(w.remote, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write("#!/bin/sh\necho protected >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"]), (1, 6), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_fetch_failure_and_lock_and_incomplete_store(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " fetch ", "action": "fail", "message": "fatal: unable to access"}])
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        w.faults_set([{"match": " ls-remote ", "action": "fail", "message": "fatal: Could not read from remote"}])
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertEqual(reply["count"], 2)
        # The lock memory-push takes
        lock = os.path.join(w.root, "memory-push.lock")
        import fcntl
        with open(lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, reply, err = w.run()
            self.assertRefused(w, code, reply, err, 11, 1, before)
        # A shallow store
        shallow = os.path.join(w.root, "shallow")
        g(w.root, "clone", "-q", "--depth", "1", "-b", w.branch, "file://" + w.remote, shallow)
        code, reply, err = w.run(store=shallow)
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertIn("shallow", reply["why"])
        g(w.store, "config", "remote.origin.promisor", "true")
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertIn("partial", reply["why"])

    def test_invalid_input(self):
        w = basic()
        before = w.tip()
        common = ["--kaizen", w.kaizen, "--store", w.store]
        bad = [[],
               [w.key(), "--kaizen", w.kaizen],
               ["delete/ws/proj/" + NOTE + "/" + w.blob + "/pull-request/kaizen/1", "--commit", w.commit, *common],
               [w.key(run="kaizen"), "--commit", w.commit, *common],
               [w.key().replace("ws/proj", "ws/a..b"), "--commit", w.commit, *common],
               [w.key().replace("ws/proj", "Ws/Proj"), "--commit", w.commit, *common],
               [w.key(), "--commit", "HEAD", *common],
               [w.key(), "--commit", w.commit, "--bogus", *common],
               [w.key(), w.key(), "--commit", w.commit, *common]]
        for args in bad:
            with self.subTest(args=args):
                code, reply, err = w.run(argv=args)
                self.assertEqual(code, 2, (args, reply, err))
                self.assertEqual(reply["decision"], "invalid")
        code, reply, err = w.run(extra=["--commit", "c" * 40])
        self.assertEqual(code, 2)
        self.assertIn("more than once", reply["why"])
        self.assertEqual(w.tip(), before)

    def test_no_store_or_two_stores_hold_the_branch(self):
        w = basic()
        g(w.store, "switch", "-q", "--detach")
        code, reply, err = w.run(store=False)
        self.assertEqual(code, 2, (reply, err))
        self.assertIn("0 stores", reply["why"])

    def test_unrecognised_relation_forms_change_nothing(self):
        forms = {
            "mapping": b"relatedTo:\n  " + NOTE.encode() + b": related-to\n",
            "nested id": b"relatedTo:\n  - target:\n      id: " + NOTE.encode() + b"\n",
            "multi-line flow": b"relatedTo: [\n  {id: " + NOTE.encode() + b"}]\n",
            "named in another key": b"supersedes: " + NOTE.encode() + b"\n",
            "anchor": b"relatedTo:\n  - id: &a " + NOTE.encode() + b"\n",
            "relatedTo twice": b"relatedTo:\n  - id: " + NOTE.encode() + b"\nrelatedTo:\n  - id: x-00000001\n",
        }
        for name, block in forms.items():
            with self.subTest(name):
                odd = b"---\ntitle: Odd\n" + block + b"memoryVersion: 1\n---\nbody\n"
                w = World({NOTE: note(NOTE), "odd-00000009": odd})
                before = w.tip()
                code, reply, err = w.run()
                self.assertEqual((code, reply["step"]), (1, 2), (name, reply, err))
                self.assertEqual(w.tip(), before)
                self.assertEqual(w.remote_file(w.path("odd-00000009")), odd)

    def test_note_with_no_relations_and_a_list_that_empties(self):
        w = World({NOTE: note(NOTE), "plain-00000001": note("plain-00000001"),
                   "only-00000002": note("only-00000002", related=[NOTE])})
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(w.remote_file(w.path("plain-00000001")), note("plain-00000001"))
        self.assertEqual(w.remote_file(w.path("only-00000002")), note("only-00000002"))
        self.assertNotIn(b"relatedTo", w.remote_file(w.path("only-00000002")))

    def test_a_note_at_both_paths_changes_nothing(self):
        w = basic()
        w.writer_commit({f"notes/{NOTE}.md": note(NOTE)})
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"]), (1, 2), (reply, err))
        self.assertEqual(w.tip(), before)


class Count(unittest.TestCase):
    """Ruling R143: what adds one, what is neutral, what ends the count, and the one notice at three."""

    def guard_replies(self, w, replies):
        path = os.path.join(w.root, "replies.json")
        with open(path, "w") as handle:
            json.dump(replies, handle)
        return {"GUARD_REPLIES": path}

    REFUSE = {"code": 11, "reply": {"decision": "refuse", "step": 3, "why": "GitHub could not answer"}}

    def test_three_counted_refusals_send_one_notice(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE] * 5)
        counts = []
        for _ in range(5):
            code, reply, err = w.run(env=env)
            self.assertEqual(code, 11, (reply, err))
            counts.append(reply["count"])
        self.assertEqual(counts, [1, 2, 3, 4, 5])
        self.assertEqual(len(w.notices()), 1)

    def test_pending_work_is_neutral_between_outages(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE])
        self.assertEqual(w.run(env=env)[1]["count"], 1)
        w.write(w.store, {w.path(NOTE): note(NOTE, body="mid-write")})
        code, reply, _ = w.run()
        self.assertEqual((code, reply["step"], reply["count"]), (11, 4, 1))
        os.remove(os.path.join(w.store, w.path(NOTE)))
        g(w.store, "checkout", "--", w.path(NOTE))
        w.faults_set([{"match": " fetch ", "action": "fail", "times": 2}])
        self.assertEqual(w.run()[1]["count"], 2)
        self.assertEqual(w.notices(), [])
        reply = w.run()[1]
        self.assertEqual(reply["count"], 3)
        self.assertEqual(len(w.notices()), 1)
        self.assertEqual(reply["notice"], "sent")

    def test_any_other_reply_ends_the_count(self):
        for ending, exit_code in (("deleted", 0), ("terminal", 12), ("invalid", 2), ("found", 10)):
            with self.subTest(ending):
                w = basic()
                last = {"deleted": {}, "terminal": {"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 3,
                                                                         "refusal": "superseded"}},
                        "invalid": {"code": 2, "reply": {"decision": "invalid"}},
                        "found": {"code": 10, "reply": {"decision": "found", "receipt": "e" * 40}}}[ending]
                env = self.guard_replies(w, [self.REFUSE, self.REFUSE, last, self.REFUSE])
                self.assertEqual([w.run(env=env)[1]["count"] for _ in range(2)], [1, 2])
                code, reply, _ = w.run(env=env)
                self.assertEqual((code, reply["count"]), (exit_code, 0))
                if ending == "deleted":
                    continue
                self.assertEqual(w.run(env=env)[1]["count"], 1)
                self.assertEqual(w.notices(), [])

    def test_the_branch_still_moving_and_the_lock_add_one(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003", body="1")})}])
        self.assertEqual(w.run(env={"MEMORY_DELETE_ATTEMPTS": "1"})[1]["count"], 1)

    def test_a_broken_count_never_stops_the_reply(self):
        for text in ("[]", "not json", '{"count": "2", "notified": false}', '{"count": -1, "notified": false}'):
            with self.subTest(text=text):
                w = basic()
                env = self.guard_replies(w, [self.REFUSE])
                folder = os.path.join(w.state, "counts")
                os.makedirs(folder)
                with open(os.path.join(folder, hashlib.sha256(w.key().encode()).hexdigest() + ".json"), "w") as handle:
                    handle.write(text)
                code, reply, err = w.run(env=env)
                self.assertEqual((code, reply["decision"], reply["count"]), (11, "refuse", None), (reply, err))
                self.assertIn("count could not be kept", reply["notice"])

    def test_a_failed_notice_is_tried_again(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE] * 4)
        env["NOTIFY_FAIL"] = "1"
        for _ in range(3):
            reply = w.run(env=env)[1]
        self.assertTrue(reply["notice"].startswith("failed"))
        env.pop("NOTIFY_FAIL")
        reply = w.run(env=env)[1]
        self.assertEqual((reply["count"], reply["notice"]), (4, "sent"))
        self.assertEqual(len(w.notices()), 1)


class Model(unittest.TestCase):
    """Seeded random histories of writers, the store's own work, races and crashes, with the tool run between them.
    The oracle decides each run's outcome and the remote's and store's contents from the history alone: notes are
    modelled as parts (body, relations), and every expected byte is generated from those parts."""

    IDS = [NOTE, "rel-a-0000000b", "rel-b-0000000c", "plain-0000000d"]

    def test_histories(self):
        seeds = int(os.environ.get("MEMORY_DELETE_MODEL_SEEDS", "60"))
        for seed in range(seeds):
            with self.subTest(seed=seed):
                self.history(seed)

    def history(self, seed):
        rnd = random.Random(seed)
        # The modelled remote: id -> (body, related) or absent
        remote = {NOTE: ("judged", ()), "rel-a-0000000b": ("a", (NOTE,)), "rel-b-0000000c": ("b", ("plain-0000000d", NOTE)),
                  "plain-0000000d": ("p", ())}
        w = World({i: note(i, body=b, related=r) for i, (b, r) in remote.items()})
        judged = note(NOTE, body="judged")
        local = dict(remote)          # the store's committed notes (HEAD)
        unpublished = set()           # ids the store's own unpublished commits touched
        dirty = {}                    # id -> bytes written, uncommitted
        deleted = False
        tips = [w.tip()]

        def render(state, i):
            body, related = state[i]
            return note(i, body=body, related=related)

        def pending_hits():
            names = {i for i in remote if NOTE in remote[i][1]} | {NOTE}
            hits = set(unpublished | set(dirty)) & names
            hits |= {i for i in unpublished if i in local and NOTE in local[i][1]}
            hits |= {i for i, data in dirty.items() if NOTE.encode() in data}
            return hits

        for step in range(rnd.randint(3, 8)):
            event = rnd.choice(["writer", "writer", "store-commit", "dirty", "publish", "clean", "run", "run", "run"])
            if event == "writer":
                target = rnd.choice(self.IDS + ["new-0000000e"])
                choice = rnd.random()
                if target == NOTE and choice < 0.3 and NOTE in remote:
                    w.writer_commit({}, delete=[w.path(NOTE)])
                    del remote[NOTE]
                elif target == NOTE and choice < 0.6:
                    w.writer_commit({w.path(NOTE): judged})
                    remote[NOTE] = ("judged", ())
                else:
                    body = f"w{seed}-{step}"
                    related = tuple(r for r in remote.get(target, ("", ()))[1]) if target in remote else \
                        ((NOTE,) if rnd.random() < 0.5 else ())
                    remote[target] = (body, related)
                    w.writer_commit({w.path(target): render(remote, target)})
            elif event == "store-commit":
                target = rnd.choice(["own-00000010", "rel-a-0000000b", "plain-0000000d"])
                related = (NOTE,) if target == "own-00000010" and rnd.random() < 0.4 else local.get(target, ("", ()))[1]
                local[target] = (f"s{seed}-{step}", related)
                w.store_commit({w.path(target): render(local, target)})
                unpublished.add(target)
                dirty.pop(target, None)   # its uncommitted edit, if any, was overwritten and committed
            elif event == "dirty":
                target = rnd.choice(["draft-00000011", "rel-b-0000000c", NOTE, "plain-0000000d"])
                related = (NOTE,) if target == "draft-00000011" and rnd.random() < 0.5 else ()
                data = note(target, body=f"d{seed}-{step}", related=related)
                w.write(w.store, {w.path(target): data})
                dirty[target] = data
            elif event == "publish" and unpublished and not dirty:
                # memory-push: rebase the store's commits onto the remote and push them
                if g(w.store, "pull", "-q", "--rebase", "origin", w.branch, check=False) is None:
                    # The store's own commit conflicts with a writer's: memory-push fails that store too
                    g(w.store, "rebase", "--abort")
                else:
                    g(w.store, "push", "-q", "origin", f"HEAD:{w.branch}")
                    for i in unpublished:
                        if i in local:
                            remote[i] = local[i]
                    unpublished.clear()
                    local = dict(remote)
            elif event == "clean" and dirty:
                for i in dirty:
                    full = os.path.join(w.store, w.path(i))
                    if g(w.store, "ls-files", w.path(i)):
                        g(w.store, "checkout", "--", w.path(i))
                    else:
                        os.remove(full)
                dirty.clear()
            elif event == "run":
                race = rnd.random() < 0.25
                crash = not race and rnd.random() < 0.15
                if race:
                    racer = rnd.choice(["plain-0000000d", NOTE])
                    rbody = f"race{seed}-{step}"
                    rrel = remote.get(racer, ("", ()))[1]
                    w.faults_set([{"match": " push --porcelain", "action": "before",
                                   "run": w.race_command({w.path(racer): note(racer, body=rbody, related=rrel)})}])
                elif crash:
                    w.faults_set([{"match": " push --porcelain", "action": "kill-after"}])
                else:
                    w.faults_set([])
                expected_found = deleted
                code, reply, err = w.run()
                raced = race and json.load(open(w.faults))[0].get("used")
                if raced:
                    remote[racer] = (rbody, rrel)
                if expected_found:
                    self.assertEqual(code, 10, (seed, step, reply, err))
                elif NOTE not in remote or render(remote, NOTE) != judged:
                    self.assertEqual((code, reply and reply["refusal"]), (12, "blob-changed"), (seed, step, reply, err))
                elif pending_hits():
                    self.assertEqual((code, reply["step"]), (11, 4), (seed, step, reply, err, pending_hits()))
                elif crash:
                    self.assertEqual(code, -9, (seed, step, err))
                    deleted = True
                else:
                    self.assertEqual(code, 0, (seed, step, reply, err))
                    deleted = True
                if deleted and NOTE in remote and code in (0, -9):
                    del remote[NOTE]
                    for i, (body, related) in list(remote.items()):
                        remote[i] = (body, tuple(r for r in related if r != NOTE))
                    if code == 0 and reply["store-update"]["state"] == "updated" and not unpublished:
                        local = dict(remote)
                    elif code == 0 and reply["store-update"]["state"] == "updated":
                        for i, entry in remote.items():
                            if i not in unpublished:
                                local[i] = entry
                        local.pop(NOTE, None)
            # Invariants after every event, from the model alone
            tip = w.tip()
            self.assertEqual(g(w.remote, "merge-base", "--is-ancestor", tips[-1], tip, check=False), "",
                             f"seed {seed}: the remote moved by a forced push")
            tips.append(tip)
            self.assertLessEqual(len(w.key_commits(w.key())), 1, f"seed {seed}: two commits carry the key")
            for i in set(self.IDS) | {"new-0000000e", "own-00000010"}:
                expect = render(remote, i) if i in remote else None
                self.assertEqual(w.remote_file(w.path(i)), expect, f"seed {seed} step {step}: {i} on the remote")
            for i, data in dirty.items():
                with open(os.path.join(w.store, w.path(i)), "rb") as handle:
                    self.assertEqual(handle.read(), data, f"seed {seed}: an uncommitted edit was lost")
            for i in unpublished:
                if i in local:
                    proc = subprocess.run([REAL_GIT, "-C", w.store, "cat-file", "blob", f"HEAD:{w.path(i)}"],
                                          capture_output=True)
                    self.assertEqual(proc.stdout, render(local, i), f"seed {seed}: the store's own commit was lost")


class RealGuard(unittest.TestCase):
    """The real `lifecycle.py may-delete`, from a clone of the Kaizen checkout MEMORY_DELETE_KAIZEN at its HEAD, at a
    commit that adds dispositions of the test note. Skipped without it. uv runs offline, from its cache."""

    @classmethod
    def setUpClass(cls):
        cls.source = os.environ.get("MEMORY_DELETE_KAIZEN")
        if not cls.source:
            raise unittest.SkipTest("MEMORY_DELETE_KAIZEN is not set")

    def kaizen(self, w, dispositions):
        repo = os.path.join(w.root, "kaizen-real")
        if not os.path.exists(repo):
            g(w.root, "clone", "-q", "--no-hardlinks", self.source, repo)
            g(repo, "checkout", "-q", "--detach", g(self.source, "rev-parse", "HEAD"))
        key = hashlib.sha256(f"{w.branch}:{NOTE}".encode()).hexdigest()[:12]
        for run, text in dispositions.items():
            w.write(repo, {f"records/nightly-memory/dispositions/n-{key}/{run}.yml": text.encode()})
        g(repo, "add", "-A")
        g(repo, "commit", "-qm", "test: dispositions")
        w.kaizen, w.commit = repo, g(repo, "rev-parse", "HEAD")
        pulls = os.path.join(w.root, "pulls.json")
        with open(pulls, "w") as handle:
            json.dump({}, handle)
        return pulls

    @staticmethod
    def disposition(w, run, judgement="delete", kept=False):
        key = hashlib.sha256(f"{w.branch}:{NOTE}".encode()).hexdigest()[:12]
        lines = [
            "note:", f"  key: n-{key}", f"  branch: {w.branch}", f"  id: {NOTE}", f"  path: {w.path(NOTE)}",
            f"  blob: {w.blob}", f"run: {run}", f"night: {run.split('.')[0]}", "verdict:", f"  id: {NOTE}",
            f"  branch: {w.branch}", f"  path: {w.path(NOTE)}", f"  blob: {w.blob}", f"  judgement: {judgement}",
            "  misfiled: false", "  fix-failed: false", "  related: []", "  confidence: high",
            "  reason: The advice in this test note is no longer true.", "  lessons:", f"    - {NOTE}#1"]
        if kept:
            lines += ["kept-on-purpose:", "  why: operator-profile",
                      "lessons:", f"  - id: {NOTE}#1", "    state: hold", "intents: []"]
        else:
            lines += ["lessons:", f"  - id: {NOTE}#1", "    state: drop", "    evidence:",
                      "      - part: The advice in this test note", "        source: verdict",
                      "        quote: no longer true",
                      "intents:", "  - kind: delete", f"    key: delete/{w.branch}/{NOTE}/{w.blob}/{run}"]
        return "\n".join(lines) + "\n"

    def run_real(self, w, pulls, run=RUN):
        path = os.pathsep.join(p for p in BASE_ENV["PATH"].split(os.pathsep) if p != STUB_GUARD)
        cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, env=os.environ).stdout.strip()
        return w.run(key=w.key(run=run), extra=["--pulls", pulls],
                     env={"PATH": path, "UV_OFFLINE": "1", "UV_CACHE_DIR": cache})

    def test_acts_then_finds_its_receipt(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN)})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["guard"]["decision"], "act")
        self.assertIsNone(w.remote_blob(NOTE))
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["guard"]["decision"]), (10, "found"), (reply, err))

    def test_blob_changed(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN)})
        w.writer_commit({w.path(NOTE): note(NOTE, body="changed")})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["step"], reply["refusal"]), (12, 2, "blob-changed"), (reply, err))

    def test_superseded(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN), "2026-12-07.1": self.disposition(w, "2026-12-07.1")})
        before = w.tip()
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["step"], reply["refusal"]), (12, 3, "superseded"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_kept_on_purpose(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN),
                                "2026-12-06.2": self.disposition(w, "2026-12-06.2", judgement="keep", kept=True)})
        before = w.tip()
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["step"], reply["refusal"]), (12, 3, "kept-on-purpose"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_a_commit_the_checkout_does_not_hold_is_not_knowable(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN)})
        w.commit = "f" * 40
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["step"], reply["terminal"]), (11, 3, False), (reply, err))
        self.assertEqual(reply["count"], 1)


if __name__ == "__main__":
    unittest.main()
