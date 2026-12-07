#!/usr/bin/env -S python3 -I
"""Exercises bin/memory-delete against temporary repositories: a remote standing in for wyrd-company/memory, a bare
clone with a project worktree and a vault clone standing in for a workspace's stores, and a writer in another
workspace. The guard, `lifecycle.py may-delete`, is the stub in stubs/guard/uv unless MEMORY_DELETE_KAIZEN names a
Kaizen checkout, when the cases of RealGuard run the real one at that checkout's HEAD. git is wrapped
(stubs/git/git) to inject faults. No network, and no real memory store is read or changed.

Usage: tests/memory-delete/test.py [-v] [Case.test_name ...]
  MEMORY_DELETE_MODEL_SEEDS   histories the model test generates [60]
  MEMORY_DELETE_TOOL          the tool to test [bin/memory-delete] (tests/memory-delete/mutate.py sets it)
  MEMORY_DELETE_KEEP_TMP=1    keep the scratch folder and print where it is
  MEMORY_DELETE_TEST_ROOT     the folder the run's scratch folder is made in [the system's temporary folder]
"""
import base64
import hashlib
import importlib.machinery
import importlib.util
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.environ.get("MEMORY_DELETE_TOOL") or os.path.join(ROOT, "bin", "memory-delete")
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
# Every folder of one run goes under one parent made for the run, or under MEMORY_DELETE_TEST_ROOT when set, so a
# run's folders are removed by their exact path and nothing touches another run's
_root = os.environ.get("MEMORY_DELETE_TEST_ROOT")
if _root:
    os.makedirs(_root, exist_ok=True)
TMP = tempfile.mkdtemp(prefix="memory-delete-test.", dir=_root or None)
if os.environ.get("MEMORY_DELETE_KEEP_TMP") == "1":
    print(f"keeping {TMP}", file=sys.stderr)
else:
    import atexit
    atexit.register(shutil.rmtree, TMP, True)

BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MEMORY_", "XDG_"))
            and k not in ("OPERATOR", "VAULT_PATH", "T3CODE_THREAD_ID")}
BASE_ENV.update(PATH=os.pathsep.join([STUB_GIT, STUB_GUARD, os.environ["PATH"]]), REAL_GIT=REAL_GIT,
                GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="test",
                GIT_AUTHOR_EMAIL="test@example.com", GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.com")
BRANCH = "ws/proj"
RUN = "2026-12-06.1"
NOTE = "the-note-under-delete-0000000a"
DIR = ".mnemonic/notes"
MARK = "zq-marker-5d1e9"
REPLY_KEYS = ("decision", "key", "terminal", "step", "refusal", "why", "holds", "unsettled", "receipt", "ends", "path",
              "later", "ref", "tip", "conflict", "owed", "unknown", "kaizen")


def g(cwd, *args, check=True, env=None):
    proc = subprocess.run([REAL_GIT, "-C", cwd, *args], capture_output=True, env=dict(BASE_ENV, **(env or {})))
    if check and proc.returncode:
        raise AssertionError(f"git {args}: {proc.stderr.decode()}")
    if proc.returncode:
        return None
    return proc.stdout.decode().strip()


PARTS = {}   # the bytes of every note the tests render -> its relatedTo ids, so oracles never parse a note


def note(note_id, title=None, related=(), body=None, vault_paths=None):
    """A note as mnemonic writes it, from its parts: the oracles build expected bytes from these, not from the tool."""
    title = title or f"Title of {note_id}"
    text = f"---\ntitle: {title}\ntags:\n  - observation\nlifecycle: permanent\n" \
           "createdAt: '2026-12-01T00:00:00.000Z'\nupdatedAt: '2026-12-01T00:00:00.000Z'\nalwaysLoad: false\n" \
           "project: github-com-wyrd-company-memory\nprojectName: memory\n"
    if related:
        text += "relatedTo:\n"
        for r in related:
            text += f"  - id: {r}\n    type: related-to\n"
            if vault_paths and r in vault_paths:
                text += f"    vaultPath: {vault_paths[r]}\n"
    text += f"memoryVersion: 1\n---\n{body or 'Body of ' + note_id}\n"
    data = text.encode()
    PARTS[data] = tuple(related)
    return data


def load_tool():
    loader = importlib.machinery.SourceFileLoader("memory_delete_under_test", TOOL)
    spec = importlib.util.spec_from_loader("memory_delete_under_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class World:
    """A remote, a bare clone with a worktree on BRANCH (the store), a vault clone of main, a writer, a Kaizen dir."""

    def __init__(self, notes, branch=BRANCH, layout=DIR, raw=None):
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
        self.write(seed, raw or {})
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
        # A Kaizen checkout at a commit holding the records' shared schema (kaizen 51192b8's, a fixture), from which
        # the tool reads the pull-request key grammar
        self.kaizen = os.path.realpath(os.path.join(self.root, "kaizen"))
        g(self.root, "init", "-q", "-b", "main", self.kaizen)
        with open(os.path.join(HERE, "fixtures", "common.schema.yml"), "rb") as handle:
            self.write(self.kaizen, {"records/nightly-memory/schemas/common.schema.yml": handle.read()})
        g(self.kaizen, "add", "-A")
        g(self.kaizen, "commit", "-qm", "the records' schema")
        self.commit = g(self.kaizen, "rev-parse", "HEAD")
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
        return g(self.remote, "rev-parse", "--verify", "--quiet", f"refs/heads/{self.branch}", check=False)

    def refs(self):
        """Every ref of the remote and what it points at."""
        out = g(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines())

    def remote_blob(self, note_id, ref=None):
        out = g(self.remote, "ls-tree", ref or f"refs/heads/{self.branch}", "--", self.path(note_id))
        return out.split()[2] if out else None

    def remote_file(self, path, ref=None):
        proc = subprocess.run([REAL_GIT, "-C", self.remote, "cat-file", "blob",
                               f"{ref or 'refs/heads/' + self.branch}:{path}"], capture_output=True)
        return proc.stdout if proc.returncode == 0 else None

    def store_file(self, path, rev="HEAD"):
        proc = subprocess.run([REAL_GIT, "-C", self.store, "cat-file", "blob", f"{rev}:{path}"], capture_output=True)
        return proc.stdout if proc.returncode == 0 else None

    def writer_commit(self, files, message="remember: a writer's note", delete=()):
        g(self.writer, "pull", "-q", "--rebase", "--autostash", "origin", self.branch)
        for path in delete:
            g(self.writer, "rm", "-q", "-r", path)
        self.write(self.writer, files)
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

    def remote_command(self, *args):
        """A command, for a `before` fault, that runs git in the remote itself (removing or rewinding the branch)."""
        return [REAL_GIT, "-C", self.remote, *args]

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

    def guard_reply(self, override):
        path = os.path.join(self.root, f"guard-{random.getrandbits(32)}.json")
        with open(path, "w") as handle:
            json.dump(override, handle)
        return {"GUARD_REPLY": path}

    def run(self, key=None, extra=(), env=None, store=True, argv=None):
        args = [TOOL, key or self.key(), "--kaizen", self.kaizen, "--commit", self.commit]
        if argv is not None:
            args, store = [TOOL, *argv], False
        if store:
            args += ["--store", self.store if store is True else store]
        full = dict(BASE_ENV, STUB_GIT_FAULTS=self.faults, GUARD_LOG=self.guard_log, STUB_GIT_LOG=self.git_log,
                    STUB_GIT_FAIL_LOG=os.path.join(self.root, "git-failures.log"),
                    MEMORY_DELETE_STATE=self.state, MEMORY_PUSH_LOCK=os.path.join(self.root, "memory-push.lock"),
                    MEMORY_DELETE_NOTIFY=os.path.join(STUBS, "notify"), NOTIFY_LOG=os.path.join(self.root, "notify.log"),
                    MEMORY_DELETE_LOCK_WAIT="2", MEMORY_PUSH_BARE=self.bare, MEMORY_PUSH_VAULT=self.vault,
                    HOME=self.root, **(env or {}))
        proc = subprocess.run([*args, *extra], capture_output=True, env=full, timeout=300)
        self.last_stdout, self.last_stderr = proc.stdout.decode(), proc.stderr.decode()
        try:
            reply = json.loads(proc.stdout)
        except ValueError:
            reply = None
        # Every git call that failed in this run, with its error, goes with the stderr the assertions print: an
        # unexpected failure names its own cause
        failures = os.path.join(self.root, "git-failures.log")
        if os.path.exists(failures):
            with open(failures) as handle:
                logged = handle.read()
            os.remove(failures)
            return proc.returncode, reply, proc.stderr.decode() + logged
        return proc.returncode, reply, proc.stderr.decode()

    def notices(self):
        path = os.path.join(self.root, "notify.log")
        if not os.path.exists(path):
            return []
        with open(path) as handle:
            return handle.read().splitlines()

    def guard_calls(self):
        if not os.path.exists(self.guard_log):
            return []
        with open(self.guard_log) as handle:
            return [json.loads(line) for line in handle]

    def key_commits(self, key):
        tip = self.tip()
        if tip is None:
            return []
        log = g(self.remote, "log", "--format=%H%x1f%(trailers:key=Kaizen-Action,valueonly)%x1e", tip)
        return [r.split("\x1f")[0].strip() for r in log.split("\x1e") if key in r.split("\x1f")[-1]]


def basic():
    return World({NOTE: note(NOTE), "related-one-0000000b": note("related-one-0000000b", related=[NOTE]),
                  "related-two-0000000c": note("related-two-0000000c", related=["other-0000000d", NOTE, "more-0000000e"]),
                  "other-0000000d": note("other-0000000d", related=["related-one-0000000b"])})


def changed_refs(before, after):
    return {ref: (before.get(ref), after.get(ref)) for ref in set(before) | set(after) if before.get(ref) != after.get(ref)}


class Deletes(unittest.TestCase):
    def test_deletes_the_note_and_each_relation_naming_it(self):
        w = basic()
        before, refs = w.tip(), w.refs()
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual((reply["decision"], reply["category"], reply["related"]), ("deleted", "deleted", 2))
        self.assertIsNone(w.remote_blob(NOTE))
        commit = w.tip()
        self.assertEqual(reply["commit"], commit)
        self.assertEqual(g(w.remote, "rev-parse", f"{commit}^@"), before)
        self.assertEqual(changed_refs(refs, w.refs()), {f"refs/heads/{w.branch}": (before, commit)})
        self.assertEqual(w.remote_file(w.path("related-one-0000000b")), note("related-one-0000000b"))
        self.assertEqual(w.remote_file(w.path("related-two-0000000c")),
                         note("related-two-0000000c", related=["other-0000000d", "more-0000000e"]))
        self.assertEqual(w.remote_file(w.path("other-0000000d")), note("other-0000000d", related=["related-one-0000000b"]))
        message = g(w.remote, "log", "-1", "--format=%B", commit)
        self.assertTrue(message.startswith(f"forget: Title of {NOTE}\n"))
        trailers = g(w.remote, "log", "-1", "--format=%(trailers:only,unfold)", commit).splitlines()
        self.assertEqual(trailers, [f"Kaizen-Delete: {NOTE}", f"Kaizen-Run: {RUN}", f"Kaizen-Action: {w.key()}"])
        # Step 7: the store is at the new head, the note gone from its work tree
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), commit)
        self.assertFalse(os.path.exists(os.path.join(w.store, w.path(NOTE))))
        self.assertEqual(reply["store-update"], {"state": "updated"})
        self.assertEqual(g(w.store, "status", "--porcelain"), "")
        self.assertEqual(g(w.store, "for-each-ref", "refs/memory-delete"), "", "the tool's own fetch ref is left")
        pushes = [line for line in open(w.git_log) if " push " in line]
        self.assertTrue(pushes)
        self.assertFalse([p for p in pushes if re.search(r"--force(?!-with-lease)| \+|-f ", p)])

    def test_plumbing_matches_a_worktree_delete_byte_for_byte(self):
        # The design says step 5 works in a throwaway worktree; the tool uses a temporary index. The same delete
        # made by hand in a checked-out worktree (git rm, the related notes written from their parts) gives the same tree.
        w = basic()
        tip = w.tip()
        hand = os.path.join(w.root, "hand")
        g(w.root, "clone", "-q", "-b", w.branch, w.remote, hand)
        g(hand, "rm", "-q", w.path(NOTE))
        w.write(hand, {w.path("related-one-0000000b"): note("related-one-0000000b"),
                       w.path("related-two-0000000c"): note("related-two-0000000c",
                                                            related=["other-0000000d", "more-0000000e"])})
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

    def test_folded_title(self):
        w = World({NOTE: note(NOTE, title=">-\n  A title folded\n  over two lines")})
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(g(w.remote, "log", "-1", "--format=%s", w.tip()), "forget: A title folded over two lines")

    def test_vault_path_entries_and_every_position(self):
        vp = {NOTE: "/home/vscode/workspace/.mnemonic", "x-00000001": "/srv/other/.mnemonic"}
        cases = {"first": [NOTE, "x-00000001", "y-00000002"], "middle": ["x-00000001", NOTE, "y-00000002"],
                 "last": ["x-00000001", "y-00000002", NOTE], "only": [NOTE], "twice": [NOTE, "x-00000001", NOTE]}
        for name, related in cases.items():
            with self.subTest(name):
                w = World({NOTE: note(NOTE), "rel-0000000b": note("rel-0000000b", related=related, vault_paths=vp)})
                code, reply, err = w.run()
                self.assertEqual(code, 0, (reply, err))
                left = [r for r in related if r != NOTE]
                self.assertEqual(w.remote_file(w.path("rel-0000000b")), note("rel-0000000b", related=left, vault_paths=vp))

    def test_mirror_store(self):
        w = basic()
        mirror = os.path.join(w.root, "mirror.git")
        g(w.root, "clone", "-q", "--mirror", w.remote, mirror)
        refs = w.refs()
        before = w.tip()
        code, reply, err = w.run(store=mirror)
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(g(mirror, "rev-parse", f"refs/heads/{w.branch}"), w.tip())
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertEqual(changed_refs(refs, w.refs()), {f"refs/heads/{w.branch}": (before, w.tip())})
        self.assertEqual(g(mirror, "for-each-ref", "refs/memory-delete"), "")
        self.assertEqual(reply["store-update"], {"state": "updated"})

    def test_mirror_already_at_the_new_head(self):
        # Whatever the git version (2.56's push by URL moves a mirror's own branch, older ones do not), a mirror whose
        # branch is already at the delete commit when step 7 runs is reported updated
        w = basic()
        mirror = os.path.join(w.root, "mirror.git")
        g(w.root, "clone", "-q", "--mirror", w.remote, mirror)
        script = (f"import subprocess as s\n"
                  f"tip = s.run([{REAL_GIT!r}, '-C', {w.remote!r}, 'rev-parse', 'refs/heads/{w.branch}'],"
                  f" capture_output=True, text=True, check=True).stdout.strip()\n"
                  f"s.run([{REAL_GIT!r}, '-C', {mirror!r}, 'update-ref', 'refs/heads/{w.branch}', tip], check=True)\n")
        w.faults_set([{"match": "ls-remote", "action": "pass"},
                      {"match": "ls-remote", "action": "before", "run": [sys.executable, "-I", "-c", script]}])
        code, reply, err = w.run(store=mirror)
        self.assertEqual((code, reply["store-update"]), (0, {"state": "updated"}), (reply, err))
        self.assertEqual(g(mirror, "rev-parse", f"refs/heads/{w.branch}"), w.tip())

    def test_a_store_whose_branch_is_checked_out_elsewhere(self):
        # The store must be the branch's only checkout: a mirror none, a work tree itself alone
        for setup in ("a mirror with a worktree on the branch", "a second worktree forced onto the branch"):
            with self.subTest(setup):
                w = basic()
                other = os.path.join(w.root, "other-worktree")
                if setup.startswith("a mirror"):
                    store = os.path.join(w.root, "mirror.git")
                    g(w.root, "clone", "-q", "--mirror", w.remote, store)
                    g(store, "worktree", "add", "-q", other, w.branch)
                else:
                    store = True
                    g(w.bare, "worktree", "add", "-q", "--force", other, w.branch)
                w.write(other, {w.path("related-one-0000000b"): note("related-one-0000000b", related=[NOTE],
                                                                     body="edited in the other checkout")})
                head, status = g(other, "rev-parse", "HEAD"), g(other, "status", "--porcelain")
                every = {repo: g(repo, "for-each-ref", "--format=%(refname) %(objectname)")
                         for repo in (w.remote, w.bare)}
                code, reply, err = w.run(store=store)
                self.assertEqual((code, reply["category"]), (2, "store-branch-checked-out-elsewhere"), (reply, err))
                self.assertEqual((g(other, "rev-parse", "HEAD"), g(other, "status", "--porcelain")), (head, status))
                for repo, refs in every.items():
                    self.assertEqual(g(repo, "for-each-ref", "--format=%(refname) %(objectname)"), refs, repo)

    def test_mirror_branch_moved_before_step_7(self):
        w = basic()
        mirror = os.path.join(w.root, "mirror.git")
        g(w.root, "clone", "-q", "--mirror", w.remote, mirror)
        # A commit unrelated to the delete's: the mirror's branch is neither below nor above the new head
        elsewhere = g(mirror, "commit-tree", "4b825dc642cb6eb9a060e54bf8d69288fbee4904", "-m", "elsewhere")
        # Moved after the push, when the tool reads the branch back on GitHub (the second ls-remote of the run)
        w.faults_set([{"match": "ls-remote", "action": "pass"},
                      {"match": "ls-remote", "action": "before",
                       "run": [REAL_GIT, "-C", mirror, "update-ref", f"refs/heads/{w.branch}", elsewhere]}])
        code, reply, err = w.run(store=mirror)
        self.assertEqual((code, reply["store-update"]), (0, {"state": "branch-moved"}), (reply, err))
        self.assertEqual(g(mirror, "rev-parse", f"refs/heads/{w.branch}"), elsewhere)

    def test_a_bare_clone_that_is_not_a_mirror_is_refused(self):
        w = basic()
        code, reply, err = w.run(store=w.bare)
        self.assertEqual((code, reply["category"]), (2, "store-not-a-mirror"), (reply, err))
        self.assertEqual(w.remote_blob(NOTE), w.blob)


class Receipt(unittest.TestCase):
    def test_a_receipt_beside_a_note_the_tool_cannot_read(self):
        # The related notes are read only after the guard acts: a later note the tool cannot read never hides the
        # receipt, nor a final refusal
        w = basic()
        assert w.run()[0] == 0
        w.writer_commit({w.path("odd-00000009"): f"---\nrelatedTo: [{{id: {NOTE}}}]\n---\nb\n".encode()})
        code, reply, err = w.run()
        self.assertEqual((code, reply["category"]), (10, "found"), (reply, err))
        w = basic()
        w.writer_commit({w.path(NOTE): note(NOTE, body="changed"),
                         w.path("odd-00000009"): f"---\nrelatedTo: [{{id: {NOTE}}}]\n---\nb\n".encode()})
        code, reply, err = w.run()
        self.assertEqual((code, reply["category"]), (12, "blob-changed"), (reply, err))

    def test_a_commit_carrying_the_key_is_found_and_nothing_is_pushed(self):
        w = basic()
        w.writer_commit({"x": b"x\n"}, message=f"forget: earlier\n\nKaizen-Action: {w.key()}")
        tip = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["decision"], reply["commit"]), (10, "found", tip), (reply, err))
        self.assertEqual(w.tip(), tip)
        self.assertEqual(w.guard_calls()[-1]["--found"], tip)

    def test_killed_after_its_push_the_next_run_finds_its_commit(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "kill-after"}])
        code, reply, err = w.run()
        self.assertEqual(code, -9, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)
        self.assertNotEqual(g(w.store, "rev-parse", "HEAD"), w.tip())   # step 7 never ran
        code, reply, err = w.run()
        self.assertEqual(code, 10, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)
        self.assertEqual(reply["store-update"], {"state": "updated"})
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), w.tip())

    def test_a_push_that_fails_without_an_answer_is_tried_again(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "fail", "code": 128,
                       "message": "fatal: the remote end hung up unexpectedly"}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["attempts"]), (0, 2), (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)

    def test_a_push_without_an_answer_every_time_is_not_knowable(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "fail", "times": 9, "message": "fatal: timed out"}])
        code, reply, err = w.run(env={"MEMORY_DELETE_ATTEMPTS": "2"})
        self.assertEqual((code, reply["step"], reply["category"], reply["count"]), (11, 6, "push-outcome-unknown", 1))
        self.assertEqual(w.tip(), before)

    def test_a_push_reported_done_is_read_back_before_it_counts(self):
        # The push lands, then the branch is moved away before the read-back: the tool does not report deleted from
        # the push's own report; the next attempt looks again and finds its receipt in the branch's history
        w = basic()
        rules = [{"match": "ls-remote", "action": "pass", "times": 1},
                 {"match": "ls-remote", "action": "fail", "times": 1, "message": "fatal: unable to access"}]
        w.faults_set(rules)
        code, reply, err = w.run()
        self.assertEqual(code, 10, (reply, err))
        self.assertEqual(len(w.key_commits(w.key())), 1)

    def test_an_act_with_a_receipt_in_hand_is_an_error(self):
        w = basic()
        w.writer_commit({"x": b"x\n"}, message=f"forget: earlier\n\nKaizen-Action: {w.key()}")
        tip = w.tip()
        code, reply, err = w.run(env=w.guard_reply({"code": 0, "reply": {"decision": "act", "receipt": None}}))
        self.assertEqual((code, reply["step"], reply["category"]), (1, 3, "guard-reply-outside-contract"), (reply, err))
        self.assertEqual(w.tip(), tip)


class Push(unittest.TestCase):
    """Step 6 pushes one commit to one ref, leased on the parent the guard judged, and nothing else."""

    def test_the_branch_removed_before_the_push_is_not_recreated(self):
        w = basic()
        tip = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.remote_command("update-ref", "-d", f"refs/heads/{w.branch}", tip)}])
        refs = w.refs()
        code, reply, err = w.run()
        self.assertEqual((code, reply["refusal"], reply["attempts"]), (12, "blob-changed", 2), (reply, err))
        self.assertIsNone(w.tip(), "the removed branch was pushed again")
        self.assertEqual(changed_refs(refs, w.refs()), {f"refs/heads/{w.branch}": (tip, None)})
        self.assertEqual(w.guard_calls()[-1]["--head-blob"], "absent")

    def test_the_branch_rewound_before_the_push_is_judged_again(self):
        w = basic()
        older = w.tip()
        w.writer_commit({"unrelated.txt": b"later\n"})
        newer = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.remote_command("update-ref", f"refs/heads/{w.branch}", older, newer)}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["attempts"]), (0, 2), (reply, err))
        self.assertEqual(g(w.remote, "rev-parse", f"{w.tip()}^"), older, "the delete is on the rewound head")
        self.assertIsNone(w.remote_file("unrelated.txt"))
        self.assertEqual(len(w.guard_calls()), 2)

    def test_tags_are_never_pushed(self):
        for setup in ("followTags", "remote.push"):
            with self.subTest(setup):
                w = basic()
                g(w.store, "tag", "-a", "-m", "local", "local-annotated", f"origin/{w.branch}")
                g(w.store, "tag", "local-light", f"origin/{w.branch}")
                if setup == "followTags":
                    g(w.store, "config", "push.followTags", "true")
                else:
                    g(w.store, "config", "--add", "remote.origin.push", "refs/tags/*:refs/tags/*")
                    g(w.store, "config", "--add", "remote.origin.push", "refs/heads/*:refs/heads/*")
                refs, before = w.refs(), w.tip()
                code, reply, err = w.run()
                self.assertEqual(code, 0, (reply, err))
                self.assertEqual(changed_refs(refs, w.refs()), {f"refs/heads/{w.branch}": (before, w.tip())})

    def test_a_push_reported_as_forced_is_an_error(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "fake-forced"}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"], reply["category"]), (1, 6, "push-forced"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_a_push_report_for_another_ref_is_an_error(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "fake-foreign"}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"], reply["category"]), (1, 6, "push-refused"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_the_lease_names_the_head_the_guard_judged(self):
        # Between the fetch and the push a writer moves the branch, and something (a mnemonic push, a fetch) moves
        # the store's own remote-tracking ref along with it: a lease with no explicit expected commit would take that
        # ref for the expected one and push over the writer's commit
        for store_kind in ("work tree", "mirror"):
            with self.subTest(store_kind):
                w = basic()
                mirror = os.path.join(w.root, "mirror.git")
                if store_kind == "mirror":
                    g(w.root, "clone", "-q", "--mirror", w.remote, mirror)
                tracking = (mirror, f"refs/heads/{w.branch}") if store_kind == "mirror" else \
                    (w.store, f"refs/remotes/origin/{w.branch}")
                script = (f"import subprocess as s, sys\n"
                          f"s.run(sys.argv[1:], check=True)\n"
                          f"tip = s.run([{REAL_GIT!r}, '-C', {w.remote!r}, 'rev-parse', 'refs/heads/{w.branch}'],"
                          f" capture_output=True, text=True, check=True).stdout.strip()\n"
                          f"s.run([{REAL_GIT!r}, '-C', {tracking[0]!r}, 'update-ref', {tracking[1]!r}, tip], check=True)\n")
                racer = w.race_command({w.path("racer-00000003"): note("racer-00000003")})
                w.faults_set([{"match": " push --porcelain", "action": "before",
                               "run": [sys.executable, "-I", "-c", script, *racer]}])
                code, reply, err = w.run(store=mirror if store_kind == "mirror" else True)
                self.assertEqual((code, reply["attempts"]), (0, 2), (reply, err))
                racer_commit = g(w.remote, "log", "--format=%H", "-1", "--grep=racing writer", f"refs/heads/{w.branch}")
                self.assertTrue(racer_commit)
                self.assertEqual(g(w.remote, "merge-base", "--is-ancestor", racer_commit, w.tip(), check=False), "",
                                 "the writer's commit was pushed over")
                self.assertIsNotNone(w.remote_blob("racer-00000003"))

    def test_a_remote_whose_push_url_differs_is_not_pushed_from(self):
        for setup in ("pushurl", "two push URLs", "pushInsteadOf"):
            with self.subTest(setup):
                w = basic()
                other = os.path.join(w.root, "other.git")
                g(w.root, "clone", "-q", "--bare", w.remote, other)
                if setup == "pushurl":
                    g(w.store, "config", "remote.origin.pushurl", other)
                elif setup == "two push URLs":
                    g(w.store, "config", "--add", "remote.origin.pushurl", w.remote)
                    g(w.store, "config", "--add", "remote.origin.pushurl", other)
                else:
                    g(w.store, "config", f"url.{other}.pushInsteadOf", w.remote)
                every = {repo: g(repo, "for-each-ref", "--format=%(refname) %(objectname)")
                         for repo in (w.remote, other, w.bare)}
                code, reply, err = w.run()
                expected = "store-url-rewritten" if setup == "pushInsteadOf" else "store-push-url-differs"
                self.assertEqual((code, reply["category"]), (1, expected), (reply, err))
                for repo, refs in every.items():
                    self.assertEqual(g(repo, "for-each-ref", "--format=%(refname) %(objectname)"), refs, repo)

    def test_a_url_rewriting_rule_in_any_scope_refuses_the_store(self):
        # R165: no rule of Git's URL rewriting is predicted; one that applies to the remote, in any scope, refuses. Each
        # kind of rule alone, in each scope; the system scope through the Git wrapper (STUB_GIT_CONFIG_SYSTEM), which
        # sets GIT_CONFIG_SYSTEM after the tool cleaned its environment, as /etc/gitconfig would be read
        cases = [(scope, kind) for scope in ("local", "worktree", "global", "include", "system")
                 for kind in ("insteadOf", "pushInsteadOf")] + [("chained", None)]
        for scope, kind in cases:
            with self.subTest(scope=scope, kind=kind):
                w = basic()
                other = os.path.join(w.root, "other.git")
                g(w.root, "clone", "-q", "--bare", w.remote, other)
                key, value = f"url.{other}.{kind}", w.remote
                env = {}
                if scope == "local":
                    g(w.store, "config", key, value)
                elif scope == "worktree":
                    # Per-worktree config, set up as git documents it: core.bare moves to the main worktree's own file
                    g(w.bare, "config", "extensions.worktreeConfig", "true")
                    g(w.bare, "config", "--worktree", "core.bare", "true")
                    g(w.bare, "config", "--unset", "core.bare")
                    g(w.store, "config", "--worktree", key, value)
                elif scope == "global":
                    g(w.root, "config", "--file", os.path.join(w.root, ".gitconfig"), key, value)
                elif scope == "include":
                    g(w.root, "config", "--file", os.path.join(w.root, "included"), key, value)
                    g(w.root, "config", "--file", os.path.join(w.root, ".gitconfig"), "include.path",
                      os.path.join(w.root, "included"))
                elif scope == "system":
                    g(w.root, "config", "--file", os.path.join(w.root, "system"), key, value)
                    env = {"STUB_GIT_CONFIG_SYSTEM": os.path.join(w.root, "system")}
                else:
                    # The round 3 reproduction: the remote's URL is an alias that insteadOf expands, and a pushInsteadOf
                    # matches the expanded URL
                    g(w.store, "config", "remote.origin.url", "memalias:")
                    g(w.store, "config", f"url.{w.remote}.insteadOf", "memalias:")
                    g(w.store, "config", f"url.{other}.pushInsteadOf", w.remote)
                every = {repo: g(repo, "for-each-ref", "--format=%(refname) %(objectname)")
                         for repo in (w.remote, other, w.bare)}
                code, reply, err = w.run(env=env)
                self.assertEqual((code, reply["category"]), (1, "store-url-rewritten"), (reply, err))
                for repo, refs in every.items():
                    self.assertEqual(g(repo, "for-each-ref", "--format=%(refname) %(objectname)"), refs, repo)
        # A rule whose value is a strict prefix of the remote's URL applies too; one that applies to no URL of the
        # remote, or names the remote's URL only as the URL it rewrites to, leaves the store as it is
        w = basic()
        g(w.store, "config", f"url.{w.root}/other.git.insteadOf", w.remote[:-4])
        self.assertEqual(w.run()[1]["category"], "store-url-rewritten")
        w = basic()
        g(w.store, "config", "url.https://example.invalid/.insteadOf", "git@example.invalid:")
        g(w.store, "config", f"url.{w.remote}.insteadOf", w.remote + "-and-more")
        self.assertEqual(w.run()[0], 0)

    def test_a_push_reported_done_but_not_on_the_branch_is_not_a_delete(self):
        # git reports the push done, but GitHub's branch is still where it was: the read-back finds another head, so
        # that attempt is not a delete; the next one pushes for real
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " push --porcelain", "action": "fake-done"}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["attempts"], reply["commit"]), (0, 2, w.tip()), (reply, err))
        self.assertEqual(g(w.remote, "rev-parse", f"{w.tip()}^"), before)
        self.assertEqual(len(w.key_commits(w.key())), 1)

    def test_a_push_hook_refusal_is_an_error(self):
        w = basic()
        hook = os.path.join(w.remote, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write(f"#!/bin/sh\necho 'protected {MARK}' >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"], reply["category"]), (1, 6, "push-refused"), (reply, err))
        self.assertEqual(w.tip(), before)
        self.assertNotIn(MARK, w.last_stdout + w.last_stderr)


class Tree(unittest.TestCase):
    """Step 2 reads the exact entry at both paths; anything but a regular file is a refusal, never absence."""

    def assertNothing(self, w, code, reply, err, category, before):
        self.assertEqual((code, reply["step"], reply["category"]), (1, 2, category), (reply, err))
        self.assertEqual(w.tip(), before)
        self.assertEqual(w.guard_calls(), [], "the guard was asked about a path that is not a file")

    def test_a_directory_at_the_note_path(self):
        for layout, other in ((DIR, "notes"), ("notes", DIR)):
            with self.subTest(layout=layout):
                w = World({NOTE: note(NOTE)}, layout=layout)
                w.writer_commit({f"{layout}/{NOTE}.md/inside.md": b"x\n"}, delete=[f"{layout}/{NOTE}.md"])
                before = w.tip()
                code, reply, err = w.run()
                self.assertNothing(w, code, reply, err, "note-path-not-a-file", before)

    def test_a_file_in_one_layout_and_a_directory_in_the_other(self):
        w = World({NOTE: note(NOTE)})
        w.writer_commit({f"notes/{NOTE}.md/inside.md": b"x\n"})
        before = w.tip()
        code, reply, err = w.run()
        self.assertNothing(w, code, reply, err, "note-path-not-a-file", before)

    def test_a_symlink_at_the_note_path(self):
        w = World({NOTE: note(NOTE)})
        os.remove(os.path.join(w.writer, w.path(NOTE)))
        os.symlink("elsewhere.md", os.path.join(w.writer, w.path(NOTE)))
        w.writer_commit({})
        before = w.tip()
        code, reply, err = w.run()
        self.assertNothing(w, code, reply, err, "note-path-not-a-file", before)

    def test_a_folder_on_the_path_that_is_a_file(self):
        w = World({NOTE: note(NOTE)})
        w.writer_commit({"notes": b"not a folder\n"})
        before = w.tip()
        code, reply, err = w.run()
        self.assertNothing(w, code, reply, err, "note-path-not-a-file", before)

    def test_a_folder_of_the_other_layout_that_is_a_file(self):
        # The note is where the vault keeps it; `.mnemonic` beside it is a file, so that layout cannot be read
        w = World({NOTE: note(NOTE)}, layout="notes")
        w.writer_commit({".mnemonic": b"not a folder\n"})
        before = w.tip()
        code, reply, err = w.run()
        self.assertNothing(w, code, reply, err, "note-path-not-a-file", before)

    def test_a_note_at_both_paths(self):
        w = basic()
        w.writer_commit({f"notes/{NOTE}.md": note(NOTE)})
        before = w.tip()
        code, reply, err = w.run()
        self.assertNothing(w, code, reply, err, "note-at-both-paths", before)

    def test_a_note_entry_that_is_a_symlink_elsewhere(self):
        w = basic()
        os.symlink("other-0000000d.md", os.path.join(w.writer, w.path("linked-0000000f")))
        w.writer_commit({})
        before = w.tip()
        code, reply, err = w.run()
        # Read only once the guard acts (step 5): the guard is asked, and nothing is built or pushed
        self.assertEqual((code, reply["step"], reply["category"]), (1, 5, "notes-entry-not-a-file"), (reply, err))
        self.assertEqual(w.tip(), before)
        self.assertEqual(len(w.guard_calls()), 1)


def related_variants():
    """Every relatedTo form the tests try, each as (name, bytes of a related note, the expected outcome): 'refuse'
    when the note could name the deleted one in a form other than mnemonic's, ('edit', bytes) for mnemonic's form,
    and 'keep' when the note cannot name it. Built from styles of the item lines, line endings and positions."""
    other = "another-note-00000001"
    head = "---\ntitle: R\ntags:\n  - observation\n"
    tail = "memoryVersion: 1\n---\nbody\n"
    styles = {
        "plain": lambda i: f"  - id: {i}\n    type: related-to\n",
        "single-quoted": lambda i: f"  - id: '{i}'\n    type: related-to\n",
        "double-quoted": lambda i: f'  - id: "{i}"\n    type: related-to\n',
        "escaped": lambda i: '  - id: "' + i.replace("-", "\\u002d", 1) + '"\n    type: related-to\n',
        "escaped-x": lambda i: '  - id: "' + i.replace("-", "\\x2d", 1) + '"\n    type: related-to\n',
        "space-after-colon": lambda i: f"  - id:  {i}\n    type: related-to\n",
        "space-after-dash": lambda i: f"  -  id: {i}\n    type: related-to\n",
        "indent-4": lambda i: f"    - id: {i}\n      type: related-to\n",
        "type-first": lambda i: f"  - type: related-to\n    id: {i}\n",
        "anchor": lambda i: f"  - id: &a {i}\n    type: related-to\n",
        "tag": lambda i: f"  - id: !!str {i}\n    type: related-to\n",
        "trailing-comment": lambda i: f"  - id: {i} # c\n    type: related-to\n",
        "extra-field": lambda i: f"  - id: {i}\n    type: related-to\n    note: x\n",
        "column-0": lambda i: f"- id: {i}\n  type: related-to\n",
        "binary-tag": lambda i: "  - id: !!binary " + __import__("base64").b64encode(i.encode()).decode()
                                + "\n    type: related-to\n",
    }
    variants = []
    for (style, item), crlf, position in itertools.product(styles.items(), (False, True), ("first", "last")):
        for target in (NOTE, other):
            items = [item(target), styles["plain"]("third-note-00000002")]
            if position == "last":
                items.reverse()
            text = head + "relatedTo:\n" + "".join(items) + tail
            if crlf:
                text = text.replace("\n", "\r\n")
            data = text.encode()
            names_target = target == NOTE
            if style == "plain" and not crlf and names_target:
                kept = [x for x in items if NOTE not in x]
                expected = ("edit", (head + "relatedTo:\n" + "".join(kept) + tail).encode())
            elif crlf:
                expected = "refuse"   # a carriage return anywhere in a front matter is refused (R164)
            elif not names_target and "\\" not in text and "!" not in text:
                expected = "keep"   # holds no copy of the id, no escape and no tag: it cannot name the note
            else:
                expected = "refuse"
            variants.append((f"{style}/{'crlf' if crlf else 'lf'}/{position}/{'target' if names_target else 'other'}",
                             data, expected))
    whole = {
        "flow-list": "relatedTo: [{id: %s, type: related-to}]\n",
        "flow-list-spaced": "relatedTo: [  {id: %s, type: related-to}  ]\n",
        "key-with-space": "relatedTo :\n  - id: %s\n    type: related-to\n",
        "quoted-key": "'relatedTo':\n  - id: %s\n    type: related-to\n",
        "twice": "relatedTo:\n  - id: x-00000003\n    type: related-to\nrelatedTo:\n  - id: %s\n    type: related-to\n",
        "after-blank": "relatedTo:\n  - id: x-00000003\n    type: related-to\n\n  - id: %s\n    type: related-to\n",
        "after-comment": "relatedTo:\n  - id: x-00000003\n    type: related-to\n# c\n  - id: %s\n    type: related-to\n",
        "merge-key": "<<: {relatedTo: [{id: %s, type: related-to}]}\n",
        "escaped-key": '"related\\u0054o":\n  - id: %s\n    type: related-to\n',
        "vaultPath-quoted": "relatedTo:\n  - id: %s\n    type: related-to\n    vaultPath: '/a b'\n",
        "comment-after-key": "relatedTo: # c\n  - id: %s\n    type: related-to\n",
    }
    for name, field in whole.items():
        text = head + field % NOTE + tail
        variants.append((f"field/{name}", text.encode(), "refuse"))
    variants.append(("language", ("---yaml\ntitle: R\nrelatedTo:\n  - id: %s\n    type: related-to\n---\nb\n" % NOTE).encode(),
                     "refuse"))
    variants.append(("escape-elsewhere-no-relation", (head + 'subtitle: "a\\tb"\n' + tail).encode(), "keep-exact"))
    variants.append(("no-front-matter", f"just a body naming {NOTE}\n".encode(), "keep"))
    variants.append(("id-in-body-only", (head + tail + f"see {NOTE}\n").encode(), "keep"))
    return variants


class Related(unittest.TestCase):
    """relatedTo is read by a fail-closed grammar: mnemonic's one form is edited by byte offsets; any other form that
    could name the note is a refusal with nothing changed."""

    def test_generated_forms(self):
        for name, data, expected in related_variants():
            with self.subTest(name):
                w = World({NOTE: note(NOTE)}, raw={f"{DIR}/rel-0000000b.md": data})
                before = w.tip()
                code, reply, err = w.run()
                if expected == "refuse":
                    self.assertEqual((code, reply["step"], reply["category"]), (1, 5, "related-form-unknown"),
                                     (reply, err))
                    self.assertEqual(w.tip(), before)
                    self.assertEqual(w.remote_file(f"{DIR}/rel-0000000b.md"), data)
                else:
                    self.assertEqual(code, 0, (reply, err))
                    want = expected[1] if isinstance(expected, tuple) else data
                    self.assertEqual(w.remote_file(f"{DIR}/rel-0000000b.md"), want)

    def test_a_character_a_reader_may_break_at_is_a_refusal(self):
        # Whether or not the note names the deleted one: any of these in the front matter is refused, nothing read
        tool = load_tool()
        for name, ch in BREAKS.items():
            for where in WHERES:
                for related in ([NOTE], ["another-note-00000001"]):
                    lines = ["---", "title: T", "tags:", "  - observation", "lifecycle: permanent", "relatedTo:",
                             f"  - id: {related[0]}", "    type: related-to", "memoryVersion: 1", "---", "body", ""]
                    doc = "\n".join(hide(lines, ch, where)).encode()
                    with self.subTest(name=name, where=where, related=related[0]):
                        with self.assertRaises(tool.Unknown):
                            tool.relations(doc, NOTE)

    def test_every_character_of_the_set_and_bytes_that_are_not_utf8(self):
        # Every code point R164 names, and invalid UTF-8, in a key's value, a list item and the opening line's rest;
        # and the characters it allows (TAB, LF, a BOM at the start) never refused
        tool = load_tool()
        points = [*range(0x00, 0x09), *range(0x0b, 0x20), *range(0x7f, 0xa0), 0x2028, 0x2029, 0xfeff, 0xfffe, 0xffff]
        invalid = [b"\xff", b"\xc3", b"\xed\xa0\x80", b"\xc0\xaf", b"\xf8\x88\x80\x80\x80", b"\x80"]
        def doc(insert, where):
            head, value, item = b"---", b"lifecycle: permanent", b"  - observation"
            if where == "value":
                value += insert
            elif where == "item":
                item += insert
            else:
                head += insert
            return b"\n".join([head, b"title: T", b"tags:", item, value, b"---", b"body", b""])
        for where in ("value", "item", "opening line"):
            for cp in points:
                with self.subTest(where=where, cp=hex(cp)):
                    with self.assertRaises(tool.Unknown):
                        tool.relations(doc(chr(cp).encode("utf-8", "surrogatepass"), where), NOTE)
            for raw in invalid:
                with self.subTest(where=where, raw=raw):
                    with self.assertRaises(tool.Unknown):
                        tool.relations(doc(raw, where), NOTE)
            for ok in (b"\t", "é".encode(), "\u00a0".encode()):
                with self.subTest(where=where, allowed=ok):
                    if where != "opening line":
                        self.assertEqual(tool.relations(doc(ok, where), NOTE), ([], None))
        self.assertEqual(tool.relations(b"\xef\xbb\xbf" + doc(b"", "value"), NOTE), ([], None))

    def test_the_round_3_reproduction_end_to_end(self):
        crnote = (b"---\ntitle: |-\n  foo\rrelatedTo:\r  - id: " + NOTE.encode()
                  + b"\r    type: related-to\rx: y\nlifecycle: permanent\n---\nbody\n")
        w = World({NOTE: note(NOTE)}, raw={f"{DIR}/crnote-0000000b.md": crnote})
        before = w.tip()
        code, reply, err = w.run()
        self.assertEqual((code, reply["step"], reply["category"]), (1, 5, "related-form-unknown"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_every_relation_type_mnemonic_keeps(self):
        # Each of the six types, naming the note beside another item, is removed; an unknown type names nothing and is
        # left; mnemonic's reader reads no relation to the deleted note afterwards
        def typed(note_id, items):
            text = f"---\ntitle: Title of {note_id}\ntags:\n  - observation\nlifecycle: permanent\nrelatedTo:\n"
            text += "".join(f"  - id: {i}\n    type: {t}\n" for i, t in items)
            return (text + "memoryVersion: 1\n---\nbody\n").encode()
        kinds = ["related-to", "explains", "example-of", "supersedes", "derives-from", "follows", "bogus"]
        raw = {f"{DIR}/typed-{n:08x}.md": typed(f"typed-{n:08x}", [(NOTE, kind), ("x-00000001", "follows")])
               for n, kind in enumerate(kinds)}
        w = World({NOTE: note(NOTE)}, raw=raw)
        code, reply, err = w.run()
        self.assertEqual((code, reply["related"]), (0, 6), (reply, err))
        after = {}
        for n, kind in enumerate(kinds):
            path = f"{DIR}/typed-{n:08x}.md"
            want = raw[path] if kind == "bogus" else typed(f"typed-{n:08x}", [("x-00000001", "follows")])
            after[path] = w.remote_file(path)
            self.assertEqual(after[path], want, kind)
        if mnemonic_package():
            for path, reading in zip(after, mnemonic("read", list(after.values()))):
                self.assertEqual(reading["related"], ["x-00000001"], path)

    def test_an_item_of_a_type_mnemonic_skips_names_nothing(self):
        bogus = ("---\ntitle: R\nrelatedTo:\n  - id: " + NOTE + "\n    type: bogus\n  - id: x-00000001\n"
                 "    type: related-to\nmemoryVersion: 1\n---\nb\n").encode()
        w = World({NOTE: note(NOTE)}, raw={f"{DIR}/rel-0000000b.md": bogus})
        code, reply, err = w.run()
        self.assertEqual((code, reply["related"]), (0, 0), (reply, err))
        self.assertEqual(w.remote_file(f"{DIR}/rel-0000000b.md"), bogus)
        if mnemonic_package():
            self.assertEqual(mnemonic("read", [bogus])[0]["related"], ["x-00000001"])

    def test_the_deleted_notes_own_title_is_read_only_when_readable(self):
        # The note under delete, with a character R164 refuses in its front matter: mnemonic cannot read it and takes
        # its id for its title, and so does the commit subject; the delete still goes ahead
        for name, ch in BREAKS.items():
            with self.subTest(name):
                data = f"---\ntitle: foo{ch}bar\ntags:\n  - observation\n---\nbody\n".encode()
                w = World({}, raw={f"{DIR}/{NOTE}.md": data})
                code, reply, err = w.run()
                self.assertEqual(code, 0, (reply, err))
                self.assertEqual(g(w.remote, "log", "-1", "--format=%s", w.tip()), f"forget: {NOTE}")

    def test_a_file_below_a_notes_folder_is_not_a_note(self):
        nested = note("nested-0000000f", related=[NOTE])
        w = World({NOTE: note(NOTE)}, raw={f"{DIR}/archive/nested-0000000f.md": nested,
                                           f"{DIR}/archive/odd.md": b"---\nrelatedTo: [x]\n---\n"})
        os.symlink("elsewhere", os.path.join(w.writer, DIR, "archive", "link.md"))
        w.writer_commit({})
        code, reply, err = w.run()
        self.assertEqual((code, reply["related"]), (0, 0), (reply, err))
        self.assertEqual(w.remote_file(f"{DIR}/archive/nested-0000000f.md"), nested)

    def test_a_note_with_no_relations_and_a_list_that_empties(self):
        w = World({NOTE: note(NOTE), "plain-00000001": note("plain-00000001"),
                   "only-00000002": note("only-00000002", related=[NOTE])})
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(w.remote_file(w.path("plain-00000001")), note("plain-00000001"))
        self.assertEqual(w.remote_file(w.path("only-00000002")), note("only-00000002"))


def mnemonic_package():
    """mnemonic 1.0.0's installed package, the one the workspace's memory server runs (MEMORY_DELETE_MNEMONIC, else
    the npx cache), and node: the oracle for how mnemonic reads and writes a note. None when either is missing."""
    import glob
    if not shutil.which("node"):
        return None
    candidates = [os.environ["MEMORY_DELETE_MNEMONIC"]] if os.environ.get("MEMORY_DELETE_MNEMONIC") else \
        glob.glob(os.path.expanduser("~/.npm/_npx/*/node_modules/@danielmarbach/mnemonic-mcp"))
    for folder in candidates:
        try:
            with open(os.path.join(folder, "package.json")) as handle:
                if json.load(handle).get("version") == "1.0.0":
                    return folder
        except (OSError, ValueError):
            continue
    return None


def mnemonic(mode, items):
    package = mnemonic_package()
    proc = subprocess.run(["node", os.path.join(HERE, "oracle.mjs"), package, mode], capture_output=True, check=True,
                          input=json.dumps([base64.b64encode(i).decode() for i in items] if mode == "read" else items).encode())
    out = json.loads(proc.stdout)
    return [base64.b64decode(x) for x in out] if mode == "write" else out


# Characters a YAML reader may take for a line break or refuse (R164), and where each is put in a front matter
BREAKS = {"CR": "\r", "NEL": "\u0085", "LS": "\u2028", "PS": "\u2029", "a BOM": "\ufeff", "NUL": "\x00",
          "VT": "\x0b", "FF": "\x0c", "ESC": "\x1b", "DEL": "\x7f", "a C1 control": "\x9f"}
WHERES = ("a key's value", "a list item", "a relatedTo item", "a block scalar line")


def hide(lines, ch, where):
    """A front matter with ch inside one kind of line; after ch, in a block scalar, the bytes of a relatedTo entry
    (the round 3 reproduction), so a reader that breaks the line there reads a relation."""
    out = list(lines)
    if where == "a key's value":
        out = [x + ch + "x" if x.startswith("lifecycle:") else x for x in out]
    elif where == "a list item":
        out = [x + ch + "x" if x == "  - observation" else x for x in out]
    elif where == "a relatedTo item":
        out = [x + ch if x == "    type: related-to" else x for x in out]
    else:
        at = out.index("tags:")
        out[at:at] = ["note: |-", f"  foo{ch}relatedTo:{ch}  - id: {NOTE}{ch}    type: related-to{ch}x: y"]
    return out


def whole_documents(seed_count=400):
    """Front matters built at the level of the whole document, from mnemonic's own lines and from every perturbation
    of them the tests know, alone and in seeded random combinations."""
    other = "another-note-00000001"
    rnd = random.Random(7)

    def base(related, title="T", style="plain"):
        titles = {"plain": f"title: {title}", "single": f"title: '{title}: x'", "double": f'title: "{title} \\"q\\""',
                  "folded": f"title: >-\n  {title} {NOTE} relatedTo:\n  more", "literal": f"title: |-\n  relatedTo:\n    - id: {NOTE}"}
        lines = ["---", titles[style], "tags:", "  - observation", "  - 'project:kaizen'", "lifecycle: permanent",
                 "createdAt: '2026-12-01T00:00:00.000Z'"]
        if related:
            lines.append("relatedTo:")
            for r in related:
                lines += [f"  - id: {r}", "    type: related-to"]
        lines += ["memoryVersion: 1", "---", "body", ""]
        return lines

    def indent_all(lines):
        return [lines[0]] + ["  " + x if x not in ("---", "body", "") else x for x in lines[1:]]

    perturb = {
        "indent the whole mapping": indent_all,
        "a title quoted over the relatedTo lines": lambda L: [x.replace("title: T", 'title: "foo') if x == "title: T" else x
                                                             for x in L[:-3]] + ['x: bar"'] + L[-3:],
        "a plain title over two lines": lambda L: [x for y in L for x in ([y, "  continued"] if y == "title: T" else [y])],
        "an explicit key": lambda L: [x.replace("relatedTo:", "? relatedTo\n:") for x in L],
        "a comment between keys": lambda L: L[:3] + ["# a comment"] + L[3:],
        "a blank line between keys": lambda L: L[:3] + [""] + L[3:],
        "a comment inside relatedTo": lambda L: [x for y in L for x in ([y, "  # c"] if y == "relatedTo:" else [y])],
        "CRLF": lambda L: [x + "\r" for x in L],
        "a byte order mark": lambda L: ["\ufeff" + L[0]] + L[1:],
        "a blank line first": lambda L: [""] + L,
        "an anchor and alias": lambda L: [x.replace(f"  - id: {NOTE}", f"  - id: &a {NOTE}") for x in L] [:-3]
        + ["alias: *a"] + L[-3:],
        "a quoted relatedTo key": lambda L: [x.replace("relatedTo:", "'relatedTo':") for x in L],
        "a flow list": lambda L: [x for x in L if not x.startswith(("  - id", "    type"))]
        and [x.replace("relatedTo:", f"relatedTo: [{{id: {NOTE}, type: related-to}}]") for x in L
             if not x.startswith(("  - id", "    type"))],
        "a key given twice": lambda L: L[:2] + ["title: again"] + L[2:],
        "a tab": lambda L: [x.replace("    type", "\t  type") for x in L],
        "a language": lambda L: ["---yaml"] + L[1:],
        "a space after relatedTo:": lambda L: [x.replace("relatedTo:", "relatedTo: ") for x in L],
        "relatedTo nested under a key": lambda L: [("  " + x if x.startswith(("relatedTo:", "  - id", "    type")) else x)
                                                  for x in L],
        "an escaped id": lambda L: [x.replace(f"  - id: {NOTE}", '  - id: "' + NOTE.replace("-", "\\u002d", 1) + '"')
                                    for x in L],
        "a tagged id": lambda L: [x.replace(f"  - id: {NOTE}", f"  - id: !!str {NOTE}") for x in L],
        "a vaultPath": lambda L: [x for y in L for x in ([y, "    vaultPath: /home/vscode/x/.mnemonic"]
                                                          if y == "    type: related-to" else [y])],
        "a doubled item": lambda L: [x for y in L for x in ([y, f"  - id: {NOTE}", "    type: related-to"]
                                                             if y == "relatedTo:" else [y])],
        "a merge key": lambda L: L[:2] + [f"<<: {{relatedTo: [{{id: {NOTE}, type: related-to}}]}}"] + L[2:],
        "no closing line": lambda L: L[:-3],
        "a colon in a plain title": lambda L: [x.replace("title: T", "title: T: colon") for x in L],
        "a list item quoted over the lines below": lambda L: [x.replace("  - observation", "  - 'observation")
                                                             for x in L],
        "a list item that is a mapping": lambda L: [x.replace("  - observation", f"  - {{relatedTo: {NOTE}}}")
                                                   for x in L],
        "a comment after a plain title": lambda L: [x.replace("title: T", "title: T # c") for x in L],
        **{f"{name} in {where}": (lambda ch, where: lambda L: hide(L, ch, where))(ch, where)
           for name, ch in BREAKS.items() for where in WHERES},
    }
    docs = []
    relateds = [[NOTE], [other, NOTE], [NOTE, other], [other], []]
    styles = ["plain", "single", "double", "folded", "literal"]
    for related in relateds:
        for style in styles:
            docs.append((f"{style}/{len(related)}", "\n".join(base(related, style=style)).encode()))
            for name, fn in perturb.items():
                try:
                    docs.append((f"{style}/{len(related)}/{name}", "\n".join(fn(base(related, style=style))).encode()))
                except Exception:
                    pass
    for i in range(seed_count):
        lines = base(rnd.choice(relateds), style=rnd.choice(styles))
        names = rnd.sample(sorted(perturb), rnd.randint(2, 3))
        try:
            for name in names:
                lines = perturb[name](lines)
        except Exception:
            continue
        docs.append(("+".join(names), "\n".join(lines).encode()))
    return docs


class Mnemonic(unittest.TestCase):
    """The relatedTo reading checked against mnemonic 1.0.0's own: its gray-matter and validateRelatedTo read each
    note, and its writer writes the notes the tool must accept. Skipped without node and mnemonic 1.0.0."""

    @classmethod
    def setUpClass(cls):
        if not mnemonic_package():
            raise unittest.SkipTest("node or mnemonic 1.0.0 is not installed")
        cls.tool = load_tool()

    def test_whole_documents(self):
        docs = whole_documents()
        readings = mnemonic("read", [d for _, d in docs])
        refused = edited = 0
        edits = []
        for (name, doc), reading in zip(docs, readings):
            names_it = "related" in reading and NOTE in reading["related"]
            try:
                spans, _ = self.tool.relations(doc, NOTE)
            except self.tool.Unknown:
                refused += 1
                continue
            self.assertEqual(bool(spans), names_it, (name, doc, reading))
            if spans:
                try:
                    new = self.tool.drop_relation(doc, NOTE)
                except self.tool.Unknown:
                    refused += 1
                    continue
                edits.append((name, new, reading))
        for (name, new, before), after in zip(edits, mnemonic("read", [e[1] for e in edits])):
            edited += 1
            self.assertNotIn("error", after, name)
            self.assertEqual(after["related"], [r for r in before["related"] if r != NOTE], name)
            self.assertEqual((after["data"], after["content"]), (before["data"], before["content"]), name)
        self.assertGreater(refused, 100)
        self.assertGreater(edited, 10)

    def test_every_note_mnemonic_writes_is_read_and_edited_as_mnemonic_would_write_it(self):
        rnd = random.Random(11)
        titles = ["Plain title", "A: colon", "quote 'single'", 'quote "double"', "#hash", "- dash", "trailing space ",
                  "long " * 30, "unicode é ü", "back\\slash", "tab\there", "? question", "[bracket]", "{brace}", "&amp",
                  "*star", "!bang", "|pipe", ">gt", "%pct", "@at", "`tick`", "yes", "123", "null", f"names {NOTE}"]
        others = ["a-00000001", "b-00000002", NOTE]
        notes, expected = [], []
        for i in range(300):
            related = [{"id": rnd.choice(others), "type": rnd.choice(["related-to", "explains", "supersedes"])}
                       for _ in range(rnd.randint(0, 4))]
            for r in related:
                if rnd.random() < 0.3:
                    r["vaultPath"] = rnd.choice(["/home/vscode/x/.mnemonic", "/workspace/kaizen/memory/.mnemonic"])
            data = {"title": rnd.choice(titles), "tags": rnd.sample(["observation", "project:kaizen", "a b", "x:y"],
                                                                   rnd.randint(0, 3)),
                    "lifecycle": "permanent", "createdAt": "2026-12-01T00:00:00.000Z",
                    "updatedAt": "2026-12-02T00:00:00.000Z", "alwaysLoad": False,
                    "project": "github-com-wyrd-company-memory", "projectName": "memory"}
            if related:
                data["relatedTo"] = related
            data["memoryVersion"] = 1
            content = rnd.choice(["body", f"body naming {NOTE}", "relatedTo:\n  - id: x"])
            notes.append({"data": data, "content": content})
            kept = [r for r in related if r["id"] != NOTE]
            after = {k: v for k, v in data.items() if k != "relatedTo"}
            if kept:
                after = {k: v for k, v in data.items()}
                after["relatedTo"] = kept
            expected.append({"data": after, "content": content})
        written = mnemonic("write", notes)
        rewritten = mnemonic("write", expected)
        for note_, doc, want in zip(notes, written, rewritten):
            spans, _ = self.tool.relations(doc, NOTE)
            names_it = any(r["id"] == NOTE for r in note_["data"].get("relatedTo", []))
            self.assertEqual(bool(spans), names_it, doc)
            if names_it:
                self.assertEqual(self.tool.drop_relation(doc, NOTE), want, doc)


class Pending(unittest.TestCase):
    """Step 4 finds the store's own work by comparing bytes, not from what status shows."""

    def assertRefused(self, w, code, reply, err, before, head):
        self.assertEqual((code, reply["step"], reply["category"]), (11, 4, "pending-work"), (reply, err))
        self.assertEqual(w.tip(), before)
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), head)

    def test_unpublished_and_uncommitted_work(self):
        r1 = "related-one-0000000b"
        cases = {
            "unpublished commit to the note": lambda w: w.store_commit({w.path(NOTE): note(NOTE, body="local edit")}),
            "unpublished commit to a related note": lambda w: w.store_commit({w.path(r1): note(r1, related=[NOTE], body="x")}),
            "unpublished commit relating a new note": lambda w: w.store_commit(
                {w.path("new-0000000f"): note("new-0000000f", related=[NOTE])}),
            "unpublished commit deleting the note": lambda w: w.store_commit({}, delete=[w.path(NOTE)]),
            "uncommitted edit to the note": lambda w: w.write(w.store, {w.path(NOTE): note(NOTE, body="unstaged")}),
            "uncommitted edit to a related note": lambda w: w.write(w.store, {w.path(r1): note(r1, related=[NOTE], body="y")}),
            "staged edit to a related note": lambda w: (w.write(w.store, {w.path(r1): note(r1, related=[NOTE], body="z")}),
                                                         g(w.store, "add", "-f", w.path(r1))),
            "untracked note relating it": lambda w: w.write(w.store, {w.path("new-0000000f"): note("new-0000000f", related=[NOTE])}),
            "unrelated note gaining a relation": lambda w: w.write(
                w.store, {w.path("other-0000000d"): note("other-0000000d", related=[NOTE])}),
            "assume-unchanged edit to the note": lambda w: (
                g(w.store, "update-index", "--assume-unchanged", "--", w.path(NOTE)),
                w.write(w.store, {w.path(NOTE): note(NOTE, body="hidden edit")})),
            "skip-worktree edit to a related note": lambda w: (
                g(w.store, "update-index", "--skip-worktree", "--", w.path(r1)),
                w.write(w.store, {w.path(r1): note(r1, related=[NOTE], body="hidden")})),
            "skip-worktree note removed from the work tree": lambda w: (
                g(w.store, "update-index", "--skip-worktree", "--", w.path(r1)), os.remove(os.path.join(w.store, w.path(r1)))),
            "assume-unchanged unrelated note gaining a relation": lambda w: (
                g(w.store, "update-index", "--assume-unchanged", "--", w.path("other-0000000d")),
                w.write(w.store, {w.path("other-0000000d"): note("other-0000000d", related=[NOTE], body="hidden")})),
            **{f"unrelated note gaining a relation behind {name}": (lambda ch: lambda w: w.write(w.store, {
                w.path("other-0000000d"): "\n".join(hide(["---", "title: o", "tags:", "  - observation", "---", "b", ""],
                                                          ch, "a block scalar line")).encode()}))(ch)
               for name, ch in BREAKS.items()},
            "unrelated note gaining an escaped relation": lambda w: w.write(w.store, {w.path("other-0000000d"): (
                "---\ntitle: o\nrelatedTo:\n  - id: \"" + NOTE.replace("-", "\\u002d", 1) + "\"\n    type: related-to\n"
                "---\nb\n").encode()}),
            "mode change to the note": lambda w: os.chmod(os.path.join(w.store, w.path(NOTE)), 0o755),
            "staged mode change to the note": lambda w: (os.chmod(os.path.join(w.store, w.path(NOTE)), 0o755),
                                                         g(w.store, "add", "-f", w.path(NOTE))),
            "mode change to a related note": lambda w: os.chmod(os.path.join(w.store, w.path(r1)), 0o755),
            "staged mode change to a related note": lambda w: (os.chmod(os.path.join(w.store, w.path(r1)), 0o755),
                                                               g(w.store, "add", "-f", w.path(r1))),
            "unpublished mode change": lambda w: (os.chmod(os.path.join(w.store, w.path(r1)), 0o755),
                                                  g(w.store, "commit", "-qam", "chmod")),
            "intent to add in the other layout": lambda w: (w.write(w.store, {f"notes/{NOTE}.md": b""}),
                                                            g(w.store, "add", "-f", "-N", f"notes/{NOTE}.md")),
            "untracked note in the other layout": lambda w: w.write(w.store, {f"notes/{NOTE}.md": note(NOTE)}),
            "staged rename away from a related note": lambda w: g(w.store, "mv", w.path(r1), w.path("moved-0000000f")),
            "staged rename onto the note's path": lambda w: (g(w.store, "rm", "-q", w.path(NOTE)),
                                                             g(w.store, "mv", w.path("other-0000000d"), w.path(NOTE))),
            "unpublished rename away from a related note": lambda w: (
                g(w.store, "mv", w.path(r1), w.path("moved-0000000f")), g(w.store, "commit", "-qm", "rename")),
            "unpublished merge touching a related note": lambda w: (
                g(w.store, "switch", "-qc", "side"),
                w.store_commit({w.path(r1): note(r1, related=[NOTE], body="on a side branch")}),
                g(w.store, "switch", "-q", BRANCH),
                w.store_commit({w.path("own-00000001"): note("own-00000001")}),
                g(w.store, "merge", "-q", "--no-ff", "-m", "merge", "side")),
        }
        for name, make in cases.items():
            with self.subTest(name):
                w = basic()
                make(w)
                before, head = w.tip(), g(w.store, "rev-parse", "HEAD")
                code, reply, err = w.run()
                self.assertRefused(w, code, reply, err, before, head)
                self.assertGreater(reply["pending"], 0)
                self.assertEqual(reply["count"], 0, "pending work is neutral to the count")

    def test_a_mode_git_does_not_track(self):
        # With core.fileMode false, Git takes no executable bit from the work tree: a +x on disk is not pending work,
        # and a +x staged in the index is
        w = basic()
        g(w.store, "config", "core.fileMode", "false")
        os.chmod(os.path.join(w.store, w.path(NOTE)), 0o755)
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        w = basic()
        g(w.store, "config", "core.fileMode", "false")
        g(w.store, "update-index", "--chmod=+x", "--", w.path(NOTE))
        before, head = w.tip(), g(w.store, "rev-parse", "HEAD")
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, before, head)

    def test_an_edit_made_while_the_guard_answers(self):
        # The store is read only after the guard acts, and again before the push: an edit made meanwhile refuses
        w = basic()
        before, head = w.tip(), g(w.store, "rev-parse", "HEAD")
        edit = [sys.executable, "-I", "-c", "import sys; open(sys.argv[1], 'a').write('edited while the guard ran\\n')",
                os.path.join(w.store, w.path(NOTE))]
        code, reply, err = w.run(env={"GUARD_BEFORE": json.dumps(edit)})
        self.assertRefused(w, code, reply, err, before, head)

    def test_an_edit_made_while_the_commit_is_built(self):
        w = basic()
        before, head = w.tip(), g(w.store, "rev-parse", "HEAD")
        edit = [sys.executable, "-I", "-c", "import sys; open(sys.argv[1], 'a').write('edited meanwhile\\n')",
                os.path.join(w.store, w.path("related-one-0000000b"))]
        w.faults_set([{"match": " commit-tree ", "action": "before", "run": edit}])
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, before, head)

    def test_pending_work_elsewhere_does_not_refuse(self):
        w = basic()
        w.store_commit({w.path("own-00000001"): note("own-00000001")})
        w.write(w.store, {w.path("other-0000000d"): note("other-0000000d", related=["related-one-0000000b"], body="mid-write")})
        g(w.store, "add", "-f", w.path("other-0000000d"))
        w.write(w.store, {w.path("draft-00000002"): note("draft-00000002")})
        g(w.store, "update-index", "--assume-unchanged", "--", w.path("other-0000000d"))
        own = g(w.store, "rev-parse", "HEAD")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["store-update"], {"state": "updated"})
        self.assertEqual(g(w.store, "rev-parse", "HEAD^"), w.tip())
        self.assertEqual(g(w.store, "log", "-1", "--format=%s"), "remember: the store's own note")
        self.assertNotEqual(g(w.store, "rev-parse", "HEAD"), own)
        with open(os.path.join(w.store, w.path("other-0000000d")), "rb") as handle:
            self.assertEqual(handle.read(), note("other-0000000d", related=["related-one-0000000b"], body="mid-write"))
        self.assertTrue(os.path.exists(os.path.join(w.store, w.path("draft-00000002"))))
        self.assertFalse(os.path.exists(os.path.join(w.store, w.path(NOTE))))
        self.assertEqual(g(w.store, "rev-list", "--count", f"origin/{w.branch}..HEAD"), "1")   # not pushed by step 7

    def test_step_7_conflict_leaves_the_store_and_the_result(self):
        w = basic()
        w.store_commit({"shared.txt": b"store\n"})
        w.writer_commit({"shared.txt": b"writer\n"})
        head = g(w.store, "rev-parse", "HEAD")
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        self.assertEqual(reply["store-update"], {"state": "rebase-conflict"})
        self.assertEqual(g(w.store, "rev-parse", "HEAD"), head)
        self.assertEqual(g(w.store, "worktree", "list", "--porcelain").count("worktree "), 2)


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
        self.assertEqual((code, reply["refusal"], reply["terminal"], reply["step"]), (12, "blob-changed", True, 2))
        self.assertEqual(w.tip(), before)

    def test_step_2_note_absent_is_passed_as_absent(self):
        w = basic()
        w.writer_commit({}, delete=[w.path(NOTE)])
        code, reply, err = w.run()
        self.assertEqual(code, 12, (reply, err))
        self.assertEqual(w.guard_calls()[-1]["--head-blob"], "absent")

    def test_step_2_branch_gone_from_github(self):
        w = basic()
        g(w.remote, "update-ref", "-d", f"refs/heads/{w.branch}")
        code, reply, err = w.run()
        self.assertEqual(code, 12, (reply, err))
        self.assertEqual(w.guard_calls()[-1]["--head-blob"], "absent")

    def test_step_3_guard_refusals(self):
        for refusal, step in (("kept-on-purpose", 3), ("superseded", 3)):
            with self.subTest(refusal=refusal):
                w = basic()
                before = w.tip()
                code, reply, err = w.run(env=w.guard_reply({"code": 12, "reply": {
                    "decision": "refuse", "terminal": True, "step": step, "refusal": refusal, "why": refusal}}))
                self.assertRefused(w, code, reply, err, 12, step, before)
                self.assertEqual((reply["refusal"], reply["category"], reply["terminal"]), (refusal, refusal, True))

    def test_step_3_guard_refusals_for_now(self):
        shapes = {"held-by-pull-request": {"step": 3, "holds": ["pull-request/kaizen/1"]},
                  "lesson-not-settled": {"step": 3, "unsettled": [{"lesson": "a-00000001#1", "why": "open"}]},
                  "copies-disagree": {"conflict": True}, "sent-awaiting-receipt": {"conflict": False},
                  "guard-not-knowable": {}}
        for category, fields in shapes.items():
            with self.subTest(category):
                w = basic()
                before = w.tip()
                code, reply, err = w.run(env=w.guard_reply({"code": 11, "reply": dict(
                    {"decision": "refuse", "terminal": False, "why": "now"}, **fields)}))
                self.assertRefused(w, code, reply, err, 11, 3, before)
                self.assertEqual((reply["category"], reply["count"]), (category, 1))

    def test_step_6_the_branch_moved_and_the_blob_is_checked_again(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003")})}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["attempts"]), (0, 2), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertIsNotNone(w.remote_blob("racer-00000003"))
        self.assertEqual(len(w.guard_calls()), 2)

    def test_step_6_the_branch_moved_and_the_note_changed(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path(NOTE): note(NOTE, body="rewritten while the tool ran")})}])
        code, reply, err = w.run()
        self.assertEqual((code, reply["refusal"], reply["attempts"]), (12, "blob-changed", 2), (reply, err))
        self.assertIsNotNone(w.remote_blob(NOTE))
        self.assertEqual(w.key_commits(w.key()), [])

    def test_step_6_the_branch_keeps_moving(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003", body=str(i))})}
                      for i in range(3)])
        code, reply, err = w.run(env={"MEMORY_DELETE_ATTEMPTS": "3"})
        self.assertEqual((code, reply["step"], reply["category"], reply["attempts"], reply["count"]),
                         (11, 6, "branch-kept-moving", 3, 1), (reply, err))
        self.assertEqual(w.key_commits(w.key()), [])
        self.assertEqual(len(w.guard_calls()), 3)

    def test_fetch_failure_and_lock_and_incomplete_store(self):
        w = basic()
        before = w.tip()
        w.faults_set([{"match": " fetch ", "action": "fail", "message": "fatal: unable to access"}])
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertEqual(reply["category"], "fetch-failed")
        w.faults_set([{"match": " ls-remote ", "action": "fail", "message": "fatal: Could not read from remote"}])
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertEqual(reply["count"], 2)
        import fcntl
        with open(os.path.join(w.root, "memory-push.lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, reply, err = w.run()
            self.assertRefused(w, code, reply, err, 11, 1, before)
            self.assertEqual(reply["category"], "lock-held")
        shallow = os.path.join(w.root, "shallow")
        g(w.root, "clone", "-q", "--depth", "1", "-b", w.branch, "file://" + w.remote, shallow)
        code, reply, err = w.run(store=shallow)
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertEqual(reply["category"], "store-incomplete")
        g(w.store, "config", "remote.origin.promisor", "true")
        code, reply, err = w.run()
        self.assertRefused(w, code, reply, err, 11, 2, before)
        self.assertEqual(reply["category"], "store-incomplete")

    def test_the_callers_git_variables_reach_no_git_call(self):
        # Run as from a git hook in another repository: every variable that could point git elsewhere is set
        w = basic()
        decoy = os.path.join(w.root, "decoy")
        g(w.root, "init", "-q", "-b", "main", decoy)
        w.write(decoy, {"x": b"x\n"})
        g(decoy, "add", "-A")
        g(decoy, "commit", "-qm", "decoy")
        decoy_git = os.path.join(decoy, ".git")
        state = lambda: (g(decoy, "rev-parse", "HEAD"), g(decoy, "status", "--porcelain"),
                         sorted(os.listdir(os.path.join(decoy_git, "objects"))))
        before = state()
        code, reply, err = w.run(env={
            "GIT_DIR": decoy_git, "GIT_WORK_TREE": decoy, "GIT_INDEX_FILE": os.path.join(decoy_git, "index"),
            "GIT_OBJECT_DIRECTORY": os.path.join(decoy_git, "objects"), "GIT_COMMON_DIR": decoy_git,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.join(decoy_git, "objects"), "GIT_NAMESPACE": "elsewhere",
            "GIT_CONFIG_PARAMETERS": "'core.bare'='true'", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "remote.origin.url", "GIT_CONFIG_VALUE_0": decoy,
            "GIT_CEILING_DIRECTORIES": w.root, "GIT_LITERAL_PATHSPECS": "0", "GIT_GLOB_PATHSPECS": "1"})
        self.assertEqual((code, reply["category"]), (0, "deleted"), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertEqual(state(), before)
        # The guard runs without them too, keeping identity
        names = w.guard_calls()[-1]["git_env"]
        self.assertFalse(set(names) & {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                                       "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
                                       "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
                                       "GIT_CONFIG_VALUE_0", "GIT_CEILING_DIRECTORIES", "GIT_GLOB_PATHSPECS"}, names)
        self.assertIn("GIT_AUTHOR_NAME", names)

    def test_a_run_that_never_gets_the_lock_touches_nothing(self):
        # Two runs of one order: the one waiting for the lock gives up and leaves the holder's fetch ref alone
        w = basic()
        ref = f"refs/memory-delete/{hashlib.sha256(w.key().encode()).hexdigest()[:20]}"
        g(w.store, "update-ref", ref, w.tip())
        import fcntl
        with open(os.path.join(w.root, "memory-push.lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, reply, err = w.run()
        self.assertEqual((code, reply["category"]), (11, "lock-held"), (reply, err))
        self.assertEqual(g(w.store, "rev-parse", ref), w.tip())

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
               [w.key(), w.key(), "--commit", w.commit, *common],
               [w.key(), "--commit", w.commit, "--commit", w.commit, *common]]
        for args in bad:
            with self.subTest(args=args):
                code, reply, err = w.run(argv=args)
                self.assertEqual((code, reply["decision"]), (2, "invalid"), (args, reply, err))
        self.assertEqual(w.tip(), before)

    def test_no_store_holds_the_branch(self):
        w = basic()
        g(w.store, "switch", "-q", "--detach")
        code, reply, err = w.run(store=False)
        self.assertEqual((code, reply["category"]), (2, "no-single-store"), (reply, err))


class Contract(unittest.TestCase):
    """The guard's reply is held to one contract per decision. The contract below is written from task 15's README
    (Lifecycle, The command) and may_delete at kaizen 51192b8, apart from the tool's table; every case is generated
    from it: each key absent, each key given each value of a pool of types, an extra key, and every other exit."""

    K = "delete/ws/proj/the-note-under-delete-0000000a/" + "b" * 40 + "/2026-12-06.1"
    D = "/srv/kaizen"
    C = "c" * 40
    F = "f" * 40
    # The pull-request key's pattern, as the records' schema states it (kaizen 51192b8,
    # records/nightly-memory/schemas/common.schema.yml, `$defs.pull-request-key.pattern`), matched as jsonschema
    # matches it (re.search). Written here from the schema, apart from the tool, which reads it from the commit.
    SCHEMA_PR = r"^pull-request/[a-z0-9][a-z0-9-]*(/\S+)?/[1-9]\d*$"
    PR = re.compile(SCHEMA_PR)

    @classmethod
    def rules(cls):
        def null(v): return v is None
        def text(v): return type(v) is str and v != ""
        def eq(x): return lambda v: type(v) is type(x) and v == x
        def holds(v): return type(v) is list and len(v) > 0 and all(type(x) is str and cls.PR.search(x) for x in v)
        def unsettled(v): return type(v) is list and len(v) > 0 and all(
            type(x) is dict and set(x) == {"lesson", "why"} and text(x["lesson"]) and text(x["why"]) for x in v)
        def sha(v): return type(v) is str and re.fullmatch(r"[0-9a-f]{40}", v) is not None
        base = {"decision": None, "terminal": eq(False), "step": null, "refusal": null, "why": text, "holds": null,
                "unsettled": null, "receipt": null, "conflict": null}
        shapes = {
            "act": (0, dict(base, decision=eq("act"))),
            "found": (10, dict(base, decision=eq("found"), receipt=sha)),
            "held-by-pull-request": (11, dict(base, decision=eq("refuse"), step=eq(3), holds=holds)),
            "lesson-not-settled": (11, dict(base, decision=eq("refuse"), step=eq(3), unsettled=unsettled)),
            "copies-disagree": (11, dict(base, decision=eq("refuse"), conflict=eq(True))),
            "sent-awaiting-receipt": (11, dict(base, decision=eq("refuse"), conflict=eq(False))),
            "guard-not-knowable": (11, dict(base, decision=eq("refuse"))),
            "blob-changed": (12, dict(base, decision=eq("refuse"), terminal=eq(True), step=eq(2), refusal=eq("blob-changed"))),
            "kept-on-purpose": (12, dict(base, decision=eq("refuse"), terminal=eq(True), step=eq(3),
                                         refusal=eq("kept-on-purpose"))),
            "superseded": (12, dict(base, decision=eq("refuse"), terminal=eq(True), step=eq(3), refusal=eq("superseded"))),
            "guard-invalid": (2, dict(base, decision=eq("invalid"), terminal=null)),
        }
        return shapes

    @classmethod
    def expected(cls, code, reply, found):
        if not isinstance(reply, dict) or set(reply) != set(REPLY_KEYS):
            return None
        if reply["key"] != cls.K or reply["kaizen"] != {"dir": cls.D, "commit": cls.C}:
            return None
        if any(reply[k] is not None for k in ("ends", "path", "later", "ref", "tip", "owed", "unknown")):
            return None
        hits = [name for name, (c, rules) in cls.rules().items() if c == code and all(r(reply[k]) for k, r in rules.items())]
        if len(hits) != 1:
            return None
        if found is not None and (hits[0] not in ("found", "guard-invalid", "guard-not-knowable")
                                  or hits[0] == "found" and reply["receipt"] != found):
            return None
        return hits[0]

    @classmethod
    def valid(cls):
        """One valid reply of each shape."""
        fill = {"act": {"decision": "act"}, "found": {"decision": "found", "receipt": "e" * 40},
                "held-by-pull-request": {"decision": "refuse", "step": 3, "holds": ["pull-request/kaizen/1"]},
                "lesson-not-settled": {"decision": "refuse", "step": 3, "unsettled": [{"lesson": "a#1", "why": "w"}]},
                "copies-disagree": {"decision": "refuse", "conflict": True},
                "sent-awaiting-receipt": {"decision": "refuse", "conflict": False},
                "guard-not-knowable": {"decision": "refuse"},
                "blob-changed": {"decision": "refuse", "terminal": True, "step": 2, "refusal": "blob-changed"},
                "kept-on-purpose": {"decision": "refuse", "terminal": True, "step": 3, "refusal": "kept-on-purpose"},
                "superseded": {"decision": "refuse", "terminal": True, "step": 3, "refusal": "superseded"},
                "guard-invalid": {"decision": "invalid", "terminal": None}}
        out = {}
        for name, (code, _) in cls.rules().items():
            reply = dict.fromkeys(REPLY_KEYS)
            reply.update(key=cls.K, kaizen={"dir": cls.D, "commit": cls.C}, terminal=False, why="w")
            reply.update(fill[name])
            out[name] = (code, reply)
        return out

    POOL = [None, True, False, 0, 1, 2, 3, 3.0, 10, 12, "", "w", "act", "found", "refuse", "invalid", "blob-changed",
            "kept-on-purpose", "superseded", "e" * 40, "f" * 40, "E" * 40, "e" * 39, [], ["pull-request/kaizen/1"],
            ["pull-request/skill-review/review/SKILL.md/1"], ["pull-request/workspace-dotfiles/AGENTS.md/2"],
            ["pull-request/kaizen/1", "pull-request/skills/a/B C.md/3"], ["pull-request/Kaizen/1"],
            ["pull-request/kaizen/0"], ["pull-request/kaizen"], ["pull-request/kaizen/1 "], ["pull-request//1"],
            [{"lesson": "a#1", "why": "w", "extra": 1}], [{"why": "w"}], [{"lesson": "a#1", "why": ""}],
            ["x"], [1], [{"lesson": "a#1", "why": "w"}], [{"lesson": "a#1"}], {}, {"dir": "/srv/kaizen", "commit": "c" * 40},
            {"dir": "/elsewhere", "commit": "c" * 40}, {"dir": "/srv/kaizen", "commit": "d" * 40},
            "delete/ws/proj/the-note-under-delete-0000000a/" + "b" * 40 + "/2026-12-06.1", "delete/other"]

    def cases(self):
        absent = object()
        for name, (code, reply) in self.valid().items():
            for found in (None, self.F):
                for key in REPLY_KEYS:
                    for value in self.POOL + [absent]:
                        candidate = dict(reply)
                        if value is absent:
                            del candidate[key]
                        else:
                            candidate[key] = value
                        yield code, candidate, found
                yield code, dict(reply, extra=None), found
                for other in (0, 1, 2, 3, 10, 11, 12, 127, -9):
                    yield other, reply, found
                if name == "found":
                    yield code, dict(reply, receipt=self.F), found

    def test_generated_replies(self):
        tool = load_tool()

        class Args:
            key, kaizen, commit = self.K, self.D, self.C
        n = 0
        for code, reply, found in self.cases():
            n += 1
            want = self.expected(code, reply, found)
            got = tool.classify(code, reply, Args, found, self.PR)
            self.assertEqual(got, want, (code, reply, found))
        self.assertGreater(n, 5000)

    def test_every_valid_shape_and_none_other_is_accepted(self):
        tool = load_tool()

        class Args:
            key, kaizen, commit = self.K, self.D, self.C
        for name, (code, reply) in self.valid().items():
            self.assertEqual(tool.classify(code, reply, Args, None, self.PR), name)

    def test_contradictory_acts_end_to_end(self):
        cases = {"act with a receipt (P0)": {"code": 0, "reply": {"receipt": "e" * 40}},
                 "act with holds": {"code": 0, "reply": {"holds": ["pull-request/kaizen/1"]}},
                 "act about another checkout": {"code": 0, "reply": {"kaizen": {"dir": "/elsewhere", "commit": "c" * 40}}},
                 "act with an extra key": {"code": 0, "reply": {"extra": 1}},
                 "act with a step": {"code": 0, "reply": {"step": 3}},
                 "found with no receipt": {"code": 10, "reply": {"decision": "found", "receipt": None}},
                 "refuse with exit 0": {"code": 0, "reply": {"decision": "refuse"}},
                 "not JSON": {"code": 0, "raw": "act"},
                 "a crash": {"code": 1, "raw": "Traceback"}}
        for name, override in cases.items():
            with self.subTest(name):
                w = basic()
                before = w.tip()
                code, reply, err = w.run(env=w.guard_reply(override))
                self.assertEqual((code, reply["step"], reply["category"]), (1, 3, "guard-reply-outside-contract"),
                                 (reply, err))
                self.assertEqual(w.tip(), before)
                self.assertEqual(w.remote_blob(NOTE), w.blob)

    def test_an_act_for_a_note_the_head_does_not_hold_as_judged(self):
        w = basic()
        w.writer_commit({w.path(NOTE): note(NOTE, body="changed")})
        before = w.tip()
        # A reply that meets the act contract exactly: only the tool's own check of the head's blob refuses it
        code, reply, err = w.run(env=w.guard_reply({"code": 0, "reply": {
            "decision": "act", "terminal": False, "step": None, "refusal": None, "why": "act"}}))
        self.assertEqual((code, reply["category"]), (1, "guard-reply-outside-contract"), (reply, err))
        self.assertEqual(w.tip(), before)

    def test_found_with_another_receipt_than_the_one_passed(self):
        w = basic()
        w.writer_commit({"x": b"x\n"}, message=f"forget: earlier\n\nKaizen-Action: {w.key()}")
        code, reply, err = w.run(env=w.guard_reply({"code": 10, "reply": {"decision": "found", "receipt": "e" * 40}}))
        self.assertEqual((code, reply["category"]), (1, "guard-reply-outside-contract"), (reply, err))


    def test_held_keys_the_records_allow(self):
        for key in ("pull-request/skill-review/review/SKILL.md/1", "pull-request/workspace-dotfiles/AGENTS.md/2",
                    "pull-request/kaizen/1"):
            with self.subTest(key):
                w = basic()
                code, reply, err = w.run(env=w.guard_reply({"code": 11, "reply": {
                    "decision": "refuse", "terminal": False, "step": 3, "holds": [key], "why": "held"}}))
                self.assertEqual((code, reply["category"], reply["count"]), (11, "held-by-pull-request", 1), (reply, err))

    def test_the_key_grammar_is_the_commits(self):
        tool = load_tool()
        w = basic()

        class Args:
            kaizen, commit = w.kaizen, w.commit
        self.assertEqual(tool.pull_request_key_rule(Args).pattern, self.SCHEMA_PR)
        # A commit whose schema says otherwise is followed, and one without the definition is a refusal
        path = os.path.join(w.kaizen, "records/nightly-memory/schemas/common.schema.yml")
        with open(path) as handle:
            text = handle.read()
        w.write(w.kaizen, {"records/nightly-memory/schemas/common.schema.yml":
                           text.replace(self.SCHEMA_PR, "^pull-request/only-this/1$").encode()})
        g(w.kaizen, "commit", "-qam", "narrower")
        w.commit = g(w.kaizen, "rev-parse", "HEAD")
        code, reply, err = w.run(env=w.guard_reply({"code": 11, "reply": {
            "decision": "refuse", "step": 3, "holds": ["pull-request/kaizen/1"], "why": "held"}}))
        self.assertEqual((code, reply["category"]), (1, "guard-reply-outside-contract"), (reply, err))
        w.write(w.kaizen, {"records/nightly-memory/schemas/common.schema.yml": text.replace(
            "  pull-request-key:", "  pull-request-key-renamed:").encode()})
        g(w.kaizen, "commit", "-qam", "no definition")
        w.commit = g(w.kaizen, "rev-parse", "HEAD")
        code, reply, err = w.run(env=w.guard_reply({"code": 11, "reply": {
            "decision": "refuse", "step": 3, "holds": ["pull-request/kaizen/1"], "why": "held"}}))
        self.assertEqual((code, reply["category"]), (1, "kaizen-schema-unreadable"), (reply, err))

    def test_a_reply_that_could_be_read_two_ways_is_not_read(self):
        def text(w, extra_top="", extra_kaizen="", tail="", unsettled=None, decision="act", code=0, extra_kaizen_first=""):
            reply = dict.fromkeys(REPLY_KEYS)
            reply.update(key=w.key(), terminal=False, why="w", decision=decision)
            body = json.dumps(reply)[1:-1].replace('"kaizen": null', "")
            kaizen = '"kaizen": {%s"dir": %s, "commit": %s%s}' % (extra_kaizen_first, json.dumps(w.kaizen),
                                                                 json.dumps(w.commit), extra_kaizen)
            if unsettled is not None:
                body = body.replace('"unsettled": null', '"unsettled": ' + unsettled)
            raw = "{" + extra_top + body.rstrip(", ") + ", " + kaizen + "}" + tail
            return {"code": code, "raw": raw}
        cases = {
            "a repeated receipt": lambda w: text(w, extra_top='"receipt": "%s", ' % ("e" * 40)),
            "a repeated decision": lambda w: text(w, extra_top='"decision": "refuse", '),
            # The wrong value first and the right one last, so a decoder that kept the last would accept the reply
            "a repeated member inside kaizen": lambda w: text(w, extra_kaizen_first='"dir": "/elsewhere", '),
            "a repeated member inside unsettled": lambda w: text(
                w, decision="refuse", code=11,
                unsettled='[{"lesson": "a#1", "why": "w", "why": "x"}]'),
            "trailing text": lambda w: text(w, tail=' {"decision": "act"}'),
            "NaN": lambda w: text(w, extra_top='"extra": NaN, '),
        }
        for name, make in cases.items():
            with self.subTest(name):
                w = basic()
                before = w.tip()
                code, reply, err = w.run(env=w.guard_reply(make(w)))
                self.assertEqual((code, reply["step"], reply["category"]), (1, 3, "guard-reply-outside-contract"),
                                 (reply, err))
                self.assertEqual(w.tip(), before)
        # The same text with no member repeated is an act
        w = basic()
        code, reply, err = w.run(env=w.guard_reply(text(w)))
        self.assertEqual(code, 0, (reply, err))


class Diagnostics(unittest.TestCase):
    """Replies and notices carry the step and a fixed category: no record value, note text or command output."""

    def assertClean(self, w):
        for channel, text in (("stdout", w.last_stdout), ("stderr", w.last_stderr), ("notices", "\n".join(w.notices()))):
            self.assertNotIn(MARK, text, channel)
        self.assertEqual(w.last_stderr, "")

    def test_a_marker_in_every_source_reaches_no_output(self):
        title = f"A title {MARK}"
        sources = {
            "note text": lambda w: w.writer_commit({w.path(NOTE): note(NOTE, title=title, body=MARK)}),
            "related note": lambda w: w.writer_commit({w.path("related-one-0000000b"): note(
                "related-one-0000000b", related=[NOTE], body=MARK)}),
            "unreadable relation": lambda w: w.writer_commit({w.path("odd-00000009"): (
                f"---\ntitle: {MARK}\nrelatedTo: [{{id: {NOTE}}}]\n---\n{MARK}\n").encode()}),
            "pending note": lambda w: w.write(w.store, {w.path(NOTE): note(NOTE, body=MARK)}),
            "count file": lambda w: (os.makedirs(os.path.join(w.state, "counts")), open(os.path.join(
                w.state, "counts", hashlib.sha256(w.key().encode()).hexdigest() + ".json"), "w").write(MARK)),
        }
        for name, make in sources.items():
            with self.subTest(name):
                w = basic()
                make(w)
                if name in ("note text",):
                    w.blob = w.remote_blob(NOTE)
                # Each run reads the note, its relations and the store, then ends in a counted refusal (no answer to
                # the push), so the third reaches the notice with the marker in place; a pending note is neutral, so
                # its count starts where a failed notice left it
                if name == "pending note":
                    count = os.path.join(w.state, "counts", hashlib.sha256(w.key().encode()).hexdigest() + ".json")
                    os.makedirs(os.path.dirname(count))
                    with open(count, "w") as handle:
                        handle.write('{"count": 3, "notified": false}')
                w.faults_set([{"match": " push --porcelain", "action": "fail", "times": 99,
                               "message": f"fatal: {MARK}"}])
                for _ in range(3):
                    w.run(env={"MEMORY_DELETE_ATTEMPTS": "1"})
                    self.assertClean(w)
                if name in ("note text", "related note", "count file", "pending note"):
                    self.assertEqual(len(w.notices()), 1, name)
        guard_replies = {
            "why": {"code": 11, "reply": {"decision": "refuse", "why": MARK}},
            "unsettled": {"code": 11, "reply": {"decision": "refuse", "step": 3, "why": MARK,
                                                "unsettled": [{"lesson": f"{MARK}#1", "why": MARK}]}},
            "invalid": {"code": 2, "reply": {"decision": "invalid", "terminal": None, "why": MARK}},
            "outside the contract": {"code": 0, "reply": {"why": MARK, "receipt": MARK}},
            "raw": {"code": 1, "raw": f"Traceback: {MARK}"},
        }
        for name, override in guard_replies.items():
            with self.subTest(f"guard {name}"):
                w = basic()
                for _ in range(3):   # the third counted refusal sends the notice
                    w.run(env=w.guard_reply(override))
                    self.assertClean(w)


class Count(unittest.TestCase):
    """Ruling R143: what adds one, what is neutral, what ends the count, and the one notice at three."""

    REFUSE = {"code": 11, "reply": {"decision": "refuse", "why": "GitHub could not answer"}}

    def guard_replies(self, w, replies):
        path = os.path.join(w.root, "replies.json")
        with open(path, "w") as handle:
            json.dump(replies, handle)
        return {"GUARD_REPLIES": path}

    def count_file(self, w):
        return os.path.join(w.state, "counts", hashlib.sha256(w.key().encode()).hexdigest() + ".json")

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
        self.assertNotIn(NOTE, w.notices()[0], "a notice names a note by its key, never its id")
        self.assertIn("n-" + hashlib.sha256(f"{BRANCH}:{NOTE}".encode()).hexdigest()[:12], w.notices()[0])

    def test_pending_work_is_neutral_between_outages(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE])
        self.assertEqual(w.run(env=env)[1]["count"], 1)
        w.write(w.store, {w.path(NOTE): note(NOTE, body="mid-write")})
        code, reply, _ = w.run()
        self.assertEqual((code, reply["step"], reply["count"]), (11, 4, 1))
        g(w.store, "checkout", "--", w.path(NOTE))
        w.faults_set([{"match": " fetch ", "action": "fail", "times": 2}])
        self.assertEqual(w.run()[1]["count"], 2)
        self.assertEqual(w.notices(), [])
        reply = w.run()[1]
        self.assertEqual((reply["count"], reply["notice"]), (3, "sent"))
        self.assertEqual(len(w.notices()), 1)

    def test_any_other_reply_ends_the_count(self):
        endings = {"deleted": ({}, 0),
                   "terminal": ({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 3,
                                                       "refusal": "superseded"}}, 12),
                   "invalid": ({"code": 2, "reply": {"decision": "invalid", "terminal": None}}, 2),
                   "found": ({"code": 10, "reply": {"decision": "found", "receipt": "e" * 40}}, 10),
                   "error": ({"code": 0, "raw": "x"}, 1)}
        for ending, (last, exit_code) in endings.items():
            with self.subTest(ending):
                w = basic()
                env = self.guard_replies(w, [self.REFUSE, self.REFUSE, last, self.REFUSE])
                self.assertEqual([w.run(env=env)[1]["count"] for _ in range(2)], [1, 2])
                code, reply, _ = w.run(env=env)
                self.assertEqual((code, reply["count"]), (exit_code, 0))
                if ending == "deleted":
                    continue
                self.assertEqual(w.run(env=env)[1]["count"], 1)
                self.assertEqual(w.notices(), [])

    def test_the_branch_still_moving_adds_one(self):
        w = basic()
        w.faults_set([{"match": " push --porcelain", "action": "before",
                       "run": w.race_command({w.path("racer-00000003"): note("racer-00000003", body="1")})}])
        self.assertEqual(w.run(env={"MEMORY_DELETE_ATTEMPTS": "1"})[1]["count"], 1)

    def test_a_damaged_count_is_reset_and_never_holds_back_a_notice(self):
        damaged = ["[]", "not json", '{"count": "2", "notified": false}', '{"count": -1, "notified": false}',
                   '{"count": 0, "notified": true}', '{"count": 2, "notified": true}', '{"count": true, "notified": false}',
                   '{"count": 1}', '{"count": 1, "notified": false, "extra": 1}', '{"count": 1.0, "notified": false}',
                   '{"count": 1, "notified": 0}', '{"count": 0, "count": 3, "notified": true}',
                   '{"count": 3, "notified": true, "notified": false}', '{"count": NaN, "notified": false}',
                   '{"count": 1, "notified": false} {"count": 5}']
        for text in damaged:
            with self.subTest(text=text):
                w = basic()
                os.makedirs(os.path.dirname(self.count_file(w)))
                with open(self.count_file(w), "w") as handle:
                    handle.write(text)
                env = self.guard_replies(w, [self.REFUSE] * 3)
                code, reply, err = w.run(env=env)
                self.assertEqual((code, reply["decision"], reply["count"], reply.get("count-reset")),
                                 (11, "refuse", 1, "damaged"), (reply, err))
                w.run(env=env)
                reply = w.run(env=env)[1]
                self.assertEqual((reply["count"], reply["notice"]), (3, "sent"))
                self.assertEqual(len(w.notices()), 1)

    def test_a_valid_notified_count_goes_on_without_a_second_notice(self):
        w = basic()
        os.makedirs(os.path.dirname(self.count_file(w)))
        with open(self.count_file(w), "w") as handle:
            handle.write('{"count": 3, "notified": true}')
        reply = w.run(env=self.guard_replies(w, [self.REFUSE]))[1]
        self.assertEqual((reply["count"], reply.get("count-reset"), w.notices()), (4, None, []))

    def test_a_guard_that_does_not_answer_in_time_adds_one(self):
        w = basic()
        counts = [w.run(env={"GUARD_SLEEP": "3", "MEMORY_DELETE_GUARD_TIMEOUT": "1"})[1] for _ in range(3)]
        self.assertEqual([(r["category"], r["count"]) for r in counts],
                         [("guard-timeout", 1), ("guard-timeout", 2), ("guard-timeout", 3)])
        self.assertEqual(len(w.notices()), 1)

    def test_a_failed_notice_is_tried_again_on_a_neutral_reply(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE] * 3)
        env["NOTIFY_FAIL"] = "1"
        for _ in range(3):
            reply = w.run(env=env)[1]
        self.assertEqual((reply["count"], reply["notice"]), (3, "failed"))
        w.write(w.store, {w.path(NOTE): note(NOTE, body="mid-write")})
        reply = w.run()[1]
        self.assertEqual((reply["category"], reply["count"], reply["notice"]), ("pending-work", 3, "sent"))
        self.assertEqual(len(w.notices()), 1)

    def test_a_failed_notice_is_tried_again(self):
        w = basic()
        env = self.guard_replies(w, [self.REFUSE] * 4)
        env["NOTIFY_FAIL"] = "1"
        for _ in range(3):
            reply = w.run(env=env)[1]
        self.assertEqual(reply["notice"], "failed")
        env.pop("NOTIFY_FAIL")
        reply = w.run(env=env)[1]
        self.assertEqual((reply["count"], reply["notice"]), (4, "sent"))
        self.assertEqual(len(w.notices()), 1)


class Static(unittest.TestCase):
    """Every category and store-update state the tool can write is in its tables, which its docs list."""

    def test_every_category_is_listed(self):
        tool = load_tool()
        with open(TOOL) as handle:
            source = handle.read()
        used = set(re.findall(r'Stop\("\w+", [^,]+, "([a-z-]+)"', source))
        used |= set(re.findall(r'category="([a-z-]+)"', source))
        self.assertTrue(used)
        self.assertEqual(used - set(tool.CATEGORIES), set())
        states = set(re.findall(r'\{"state": "([a-z-]+)"', source))
        self.assertEqual(states - set(tool.STORE_UPDATE), set())
        for name in tool.GUARD_CONTRACT:
            self.assertIn("deleted" if name == "act" else name, tool.CATEGORIES)


class Model(unittest.TestCase):
    """Seeded random histories of writers, the store's own work, hidden edits, races and crashes, with the tool run
    between them. The oracle decides each run's outcome, and the remote's and the store's contents and refs, from the
    history alone: every note is rendered from its parts, and which notes name the deleted one is read from those
    parts, never from the tool or its reply."""

    WRITER = ["rel-a-0000000b", "rel-b-0000000c", "plain-0000000d", "new-0000000e"]
    UNIVERSE = [NOTE, "rel-a-0000000b", "rel-b-0000000c", "plain-0000000d", "new-0000000e", "own-00000010",
                "draft-00000011"]

    def test_histories(self):
        seeds = int(os.environ.get("MEMORY_DELETE_MODEL_SEEDS", "60"))
        for seed in range(seeds):
            with self.subTest(seed=seed):
                self.history(seed)

    def history(self, seed):
        rnd = random.Random(seed)
        judged = note(NOTE, body="judged")
        remote = {NOTE: judged, "rel-a-0000000b": note("rel-a-0000000b", related=(NOTE,), body="a"),
                  "rel-b-0000000c": note("rel-b-0000000c", related=("plain-0000000d", NOTE), body="b"),
                  "plain-0000000d": note("plain-0000000d", body="p")}
        w = World(dict(remote))
        base = dict(remote)       # the remote's notes at the commit the store's own work sits on
        base_commit = w.tip()
        own = {}                  # id -> bytes: the store's unpublished commits, newest last
        n_own = 0
        dirty = {}                # id -> bytes written in the store and not committed
        hidden = set()            # tracked ids with an index bit that hides their change from status
        deleted = False
        tips = [w.tip()]

        def related_of(data):
            return PARTS[data]

        def after_delete(state):
            out = {i: d for i, d in state.items() if i != NOTE}
            for i, d in list(out.items()):
                rel = related_of(d)
                if NOTE in rel:
                    body = d.split(b"---\n", 2)[2].decode().rstrip("\n")
                    out[i] = note(i, related=tuple(r for r in rel if r != NOTE), body=body)
            return out

        def settled(i):
            return base.get(i) == remote.get(i)

        def outcome(state):
            if deleted:
                return "found"
            if state.get(NOTE) != judged:
                return "blob-changed"
            touched = {i for i, d in state.items() if NOTE in related_of(d)} | {NOTE}
            for i in set(own) | set(dirty):
                if i in touched:
                    return "pending"
            for i, d in list(own.items()) + list(dirty.items()):
                if NOTE in related_of(d):
                    return "pending"
            return "act"

        for step in range(rnd.randint(3, 9)):
            event = rnd.choice(["writer", "writer", "store-commit", "dirty", "publish", "clean", "run", "run", "run"])
            busy = set(own) | set(dirty)
            if event == "writer":
                target = rnd.choice([i for i in [NOTE] + self.WRITER if i not in busy] or [None])
                if target is None:
                    continue
                if target == NOTE:
                    choice = rnd.random()
                    if choice < 0.3 and NOTE in remote:
                        w.writer_commit({}, delete=[w.path(NOTE)])
                        del remote[NOTE]
                        continue
                    data = judged if choice < 0.6 else note(NOTE, body=f"w{seed}-{step}")
                else:
                    related = related_of(remote[target]) if target in remote else ((NOTE,) if rnd.random() < 0.5 else ())
                    data = note(target, related=related, body=f"w{seed}-{step}")
                remote[target] = data
                w.writer_commit({w.path(target): data})
            elif event == "store-commit":
                target = rnd.choice([i for i in ("own-00000010", "rel-a-0000000b", "plain-0000000d")
                                     if settled(i) and i not in dirty] or [None])
                if target is None:
                    continue
                current = own.get(target, base.get(target))
                related = (NOTE,) if target == "own-00000010" and rnd.random() < 0.4 else \
                    (related_of(current) if current else ())
                data = note(target, related=related, body=f"s{seed}-{step}")
                own[target] = data
                n_own += 1
                w.store_commit({w.path(target): data})
            elif event == "dirty":
                target = rnd.choice([i for i in ("draft-00000011", "rel-b-0000000c", NOTE, "plain-0000000d")
                                     if settled(i) and i not in own] or [None])
                if target is None:
                    continue
                current = base.get(target)
                related = (NOTE,) if target == "draft-00000011" and rnd.random() < 0.5 else \
                    (related_of(current) if current else ())
                if current is not None and target not in hidden and rnd.random() < 0.35:
                    g(w.store, "update-index", rnd.choice(["--assume-unchanged", "--skip-worktree"]), "--", w.path(target))
                    hidden.add(target)
                data = note(target, related=related, body=f"d{seed}-{step}")
                w.write(w.store, {w.path(target): data})
                dirty[target] = data
            elif event == "publish" and own and not dirty:
                # memory-push: replay the store's own commits onto the remote and push them
                g(w.store, "pull", "-q", "--rebase", "origin", w.branch)
                g(w.store, "push", "-q", "origin", f"HEAD:{w.branch}")
                remote.update(own)
                own, n_own = {}, 0
                base, base_commit = dict(remote), w.tip()
            elif event == "clean" and dirty:
                for i in dirty:
                    if i in hidden:
                        # One bit per call: update-index applies only the last of two such options
                        g(w.store, "update-index", "--no-assume-unchanged", "--", w.path(i))
                        g(w.store, "update-index", "--no-skip-worktree", "--", w.path(i))
                    if i in base:
                        g(w.store, "checkout", "--", w.path(i))
                    else:
                        os.remove(os.path.join(w.store, w.path(i)))
                hidden.clear()
                dirty.clear()
            elif event == "run":
                expect = outcome(remote)
                race = crash = None
                if expect == "act":
                    roll = rnd.random()
                    choices = [i for i in (NOTE, "plain-0000000d") if i not in busy]
                    if roll < 0.25 and choices:
                        race = rnd.choice(choices)
                        rdata = note(race, related=related_of(remote[race]) if race in remote else (),
                                     body=f"race{seed}-{step}")
                        w.faults_set([{"match": " push --porcelain", "action": "before",
                                       "run": w.race_command({w.path(race): rdata})}])
                    elif roll < 0.4:
                        crash = True
                        w.faults_set([{"match": " push --porcelain", "action": "kill-after"}])
                    else:
                        w.faults_set([])
                else:
                    w.faults_set([])
                if race:
                    remote[race] = rdata
                    expect = outcome(remote)
                code, reply, err = w.run()
                where = (seed, step, expect, reply, err)
                if expect == "found":
                    self.assertEqual(code, 10, where)
                elif expect == "blob-changed":
                    self.assertEqual((code, reply["refusal"]), (12, "blob-changed"), where)
                elif expect == "pending":
                    self.assertEqual((code, reply["step"]), (11, 4), where)
                elif crash:
                    self.assertEqual(code, -9, where)
                else:
                    self.assertEqual(code, 0, where)
                if expect == "act":
                    remote = after_delete(remote)
                    deleted = True
                if code in (0, 10):
                    # Step 7 must have brought the store to the head the tool read: nothing the store holds overlaps
                    # what came in (the generator keeps the store's work off notes that differ from the remote,
                    # and step 4 keeps the delete off the store's work)
                    base, base_commit = dict(remote), w.tip()
            # Invariants after every event, from the model alone
            tip = w.tip()
            self.assertIsNotNone(g(w.remote, "merge-base", "--is-ancestor", tips[-1], tip, check=False),
                                 f"seed {seed}: the remote moved by a forced push")
            tips.append(tip)
            self.assertLessEqual(len(w.key_commits(w.key())), 1, f"seed {seed}: two commits carry the key")
            for i in self.UNIVERSE:
                self.assertEqual(w.remote_file(w.path(i)), remote.get(i), f"seed {seed} step {step}: {i} on the remote")
            # The store, read directly: its branch is its base and its own commits, its files its own work
            head = g(w.store, "rev-parse", "HEAD")
            self.assertEqual(g(w.store, "rev-parse", f"HEAD~{n_own}"), base_commit,
                             f"seed {seed} step {step}: the store's branch is not on the head it should be on")
            self.assertEqual(g(w.store, "rev-list", "--count", f"{base_commit}..{head}"), str(n_own))
            expected_head = dict(base, **own)
            for i in self.UNIVERSE:
                self.assertEqual(w.store_file(w.path(i)), expected_head.get(i), f"seed {seed} step {step}: {i} at HEAD")
                full = os.path.join(w.store, w.path(i))
                on_disk = open(full, "rb").read() if os.path.exists(full) else None
                self.assertEqual(on_disk, dirty.get(i, expected_head.get(i)), f"seed {seed} step {step}: {i} on disk")


class RealGuard(unittest.TestCase):
    """The real `lifecycle.py may-delete`, from a clone of the Kaizen checkout MEMORY_DELETE_KAIZEN at its HEAD, at a
    commit that adds dispositions of the test note. Skipped without it. uv runs offline, from its cache."""

    @classmethod
    def setUpClass(cls):
        cls.source = os.environ.get("MEMORY_DELETE_KAIZEN")
        if not cls.source:
            raise unittest.SkipTest("MEMORY_DELETE_KAIZEN is not set")

    def kaizen(self, w, dispositions, files=None, pulls=None):
        repo = os.path.join(w.root, "kaizen-real")
        if not os.path.exists(repo):
            g(w.root, "clone", "-q", "--no-hardlinks", self.source, repo)
            g(repo, "checkout", "-q", "--detach", g(self.source, "rev-parse", "HEAD"))
        key = hashlib.sha256(f"{w.branch}:{NOTE}".encode()).hexdigest()[:12]
        for run, text in dispositions.items():
            w.write(repo, {f"records/nightly-memory/dispositions/n-{key}/{run}.yml": text.encode()})
        w.write(repo, {path: text.encode() for path, text in (files or {}).items()})
        g(repo, "add", "-A")
        g(repo, "commit", "-qm", "test: dispositions")
        w.kaizen, w.commit = os.path.realpath(repo), g(repo, "rev-parse", "HEAD")
        path = os.path.join(w.root, "pulls.json")
        with open(path, "w") as handle:
            json.dump(pulls or {}, handle)
        return path

    def head(self, w, run, judgement="delete", extra_verdict=()):
        key = hashlib.sha256(f"{w.branch}:{NOTE}".encode()).hexdigest()[:12]
        return [
            "note:", f"  key: n-{key}", f"  branch: {w.branch}", f"  id: {NOTE}", f"  path: {w.path(NOTE)}",
            f"  blob: {w.blob}", f"run: {run}", f"night: {run.split('.')[0]}", "verdict:", f"  id: {NOTE}",
            f"  branch: {w.branch}", f"  path: {w.path(NOTE)}", f"  blob: {w.blob}", f"  judgement: {judgement}",
            *extra_verdict, "  misfiled: false", "  fix-failed: false", "  related: []", "  confidence: high",
            "  reason: The advice in this test note is no longer true.", "  lessons:", f"    - {NOTE}#1"]

    DROP = [f"  - id: {NOTE}#1", "    state: drop", "    evidence:", "      - part: The advice in this test note",
            "        source: verdict", "        quote: no longer true"]

    def test_held_by_a_pull_request_whose_key_names_a_file(self):
        # The records allow a file in a pull-request key, capitals and all; the real guard answers held, exit 11
        w = basic()
        text = "\n".join(self.head(w, RUN) + ["lessons:", *self.DROP, "intents:", "  - kind: pull-request",
                                               "    key: pull-request/skill-review/review/SKILL.md/1",
                                               "  - kind: delete", f"    key: {w.key()}"]) + "\n"
        pulls = self.kaizen(w, {RUN: text})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"], reply["count"]), (11, "held-by-pull-request", 1), (reply, err))

    def test_a_lesson_not_settled(self):
        # A convert verdict whose pull request closed without merging: nothing holds the note, its lesson is not
        # settled
        w = basic()
        vetting = "records/nightly-memory/2026-12-06/vetting/kaizen.yml"
        url = "https://github.com/wyrd-company/kaizen/pull/101"
        change = "Say in the catalog README that each entry names its checkout folder."
        text = "\n".join(self.head(w, RUN, "convert", ["  target: kaizen", f"  change: {change}"]) + [
            "  context: []", "lessons:", f"  - id: {NOTE}#1", "    target: kaizen", "    state: adopt",
            f"    vetting: {vetting}", "    intent: pull-request/kaizen/1", "intents:", "  - kind: pull-request",
            "    key: pull-request/kaizen/1", "    states:", "      - state: sent", "        at: 2026-12-06T03:40:00-08:00",
            "      - state: done", "        at: 2026-12-06T04:10:00-08:00", "        receipt:",
            "          thread: 5a0c6f2e-1d3b-4c8a-9e7f-2b4d6a8c0e1f", f"          pull-request: {url}",
            "      - state: ended", "        at: 2026-12-07T03:05:00-08:00", "        outcome: closed",
            "  - kind: delete", f"    key: {w.key()}"]) + "\n"
        vet = "\n".join(["target: kaizen", "base:", "  repository: wyrd-company/kaizen",
                         "  commit: 010cb11ffecbbfa4330e37ef6a5a86c09389425a", "lessons:", f"  - lesson: {NOTE}#1",
                         f"    change: {change}", "    decision: adopt",
                         "    reason: Two separate threads looked for the checkout in the wrong folder.", "    edits: [0]",
                         "edits:", "  - file: catalog/README.md", "    kind: add", "    where: The field table",
                         "    text: 'A line.'", "    lines: 1", "    reason: Says where the checkout is.", "files:",
                         "  - file: catalog/README.md", "    before: 40"]) + "\n"
        pulls = self.kaizen(w, {RUN: text}, files={vetting: vet},
                            pulls={url: {"state": "closed", "author": "wyrd-claude[bot]", "reviews": []}})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"], reply["count"]), (11, "lesson-not-settled", 1), (reply, err))

    def test_sent_and_awaiting_its_receipt(self):
        w = basic()
        text = "\n".join(self.head(w, RUN) + ["lessons:", *self.DROP, "intents:", "  - kind: delete",
                                               f"    key: {w.key()}", "    states:", "      - state: sent",
                                               "        at: 2026-12-06T05:00:00-08:00"]) + "\n"
        pulls = self.kaizen(w, {RUN: text})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"], reply["count"]), (11, "sent-awaiting-receipt", 1), (reply, err))

    def test_a_refusal_the_records_hold(self):
        w = basic()
        text = "\n".join(self.head(w, RUN) + ["lessons:", *self.DROP, "intents:", "  - kind: delete",
                                               f"    key: {w.key()}", "    states:", "      - state: refused",
                                               "        at: 2026-12-06T05:00:00-08:00", "        step: 2", "        refusal: blob-changed",
                                               "        reason: The note changed after its verdict."]) + "\n"
        pulls = self.kaizen(w, {RUN: text})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"], reply["step"]), (12, "blob-changed", 2), (reply, err))

    def test_the_key_grammar_is_read_from_the_real_schema(self):
        w = basic()
        self.kaizen(w, {RUN: self.disposition(w, RUN)})

        class Args:
            kaizen, commit = w.kaizen, w.commit
        self.assertEqual(load_tool().pull_request_key_rule(Args).pattern, Contract.SCHEMA_PR)

    @staticmethod
    def disposition(w, run, judgement="delete", kept=False, evidence=None):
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
            lines += ["lessons:", f"  - id: {NOTE}#1", "    state: drop"]
            lines += evidence or ["    evidence:", "      - part: The advice in this test note",
                                  "        source: verdict", "        quote: no longer true"]
            lines += ["intents:", "  - kind: delete", f"    key: delete/{w.branch}/{NOTE}/{w.blob}/{run}"]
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
        self.assertEqual((code, reply["category"]), (0, "deleted"), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"], reply["commit"]), (10, "found", w.tip()), (reply, err))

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
        self.assertEqual((code, reply["step"], reply["category"], reply["count"]), (11, 3, "guard-not-knowable", 1),
                         (reply, err))

    def test_a_record_value_in_the_guards_failure_reaches_no_output(self):
        w = basic()
        pulls = self.kaizen(w, {RUN: self.disposition(w, RUN, evidence=[f"    evidence: {MARK}"])})
        code, reply, err = self.run_real(w, pulls)
        self.assertEqual((code, reply["category"]), (2, "guard-invalid"), (reply, err))
        for channel in (w.last_stdout, w.last_stderr):
            self.assertNotIn(MARK, channel)


if __name__ == "__main__":
    unittest.main()
