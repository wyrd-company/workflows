#!/usr/bin/env -S python3 -I
"""Exercises bin/memory-delete against temporary repositories: a bare remote standing in for wyrd-company/memory, the
nightly run's mirror of it, and a writer pushing to it. The guard, `lifecycle.py may-delete`, is stubs/guard/uv; when
MEMORY_DELETE_KAIZEN names a Kaizen checkout, RealGuard runs the real one at that checkout's HEAD. No network.

fixtures/notes are notes mnemonic 1.0.0 wrote (its Storage.writeNote), naming the deleted note with each of the six
relation types; fixtures/forgotten holds what mnemonic writes for each once that relation is removed.

Usage: tests/memory-delete/test.py [-v] [Case.test_name ...]
"""
import atexit
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "bin", "memory-delete")
STUB_GUARD = os.path.join(HERE, "stubs", "guard")
FIXTURES = os.path.join(HERE, "fixtures")
BRANCH = "ws/proj"
RUN = "2026-12-06.1"
NOTE = "the-note-under-delete-0000000a"
DIR = ".mnemonic/notes"


def real_git():
    """The first git on PATH that is not the workspace's operator shim."""
    for folder in os.environ["PATH"].split(os.pathsep):
        candidate = os.path.join(folder, "git")
        if os.access(candidate, os.X_OK):
            with open(candidate, "rb") as handle:
                if b"git shim" not in handle.read(512):
                    return candidate
    raise SystemExit("no real git on PATH")


REAL_GIT = real_git()
TMP = tempfile.mkdtemp(prefix="memory-delete-test.")
atexit.register(shutil.rmtree, TMP, True)
os.mkdir(os.path.join(TMP, "bin"))
os.symlink(REAL_GIT, os.path.join(TMP, "bin", "git"))
BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MEMORY_", "XDG_"))}
BASE_ENV.update(PATH=os.pathsep.join([os.path.join(TMP, "bin"), STUB_GUARD, os.environ["PATH"]]),
                GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.com", GIT_COMMITTER_NAME="test",
                GIT_COMMITTER_EMAIL="test@example.com", GIT_CONFIG_NOSYSTEM="1")


def fixtures(folder):
    path = os.path.join(FIXTURES, folder)
    return {name[:-3]: pathlib.Path(path, name).read_bytes() for name in sorted(os.listdir(path))}


def g(cwd, *args, env=None):
    proc = subprocess.run([REAL_GIT, "-C", cwd, *args], capture_output=True, env=dict(BASE_ENV, HOME=TMP, **(env or {})))
    if proc.returncode:
        raise AssertionError(f"git {args}: {proc.stderr.decode()}")
    return proc.stdout.decode().strip()


class World:
    """A remote with the notes on BRANCH, the nightly run's mirror of it, a writer's clone, and a Kaizen folder."""

    def __init__(self, notes=None, layout=DIR, raw=None):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.layout = layout
        self.remote = os.path.join(self.root, "remote.git")
        g(self.root, "init", "-q", "--bare", "-b", "main", self.remote)
        seed = os.path.join(self.root, "seed")
        g(self.root, "init", "-q", "-b", "main", seed)
        self.write(seed, {"README.md": b"vault\n"})
        g(seed, "add", "-A")
        g(seed, "commit", "-qm", "init")
        g(seed, "tag", "v1")
        g(seed, "switch", "-qc", BRANCH)
        self.write(seed, {self.path(k): v for k, v in (fixtures("notes") if notes is None else notes).items()})
        self.write(seed, raw or {})
        g(seed, "add", "-A", "-f")
        g(seed, "commit", "-qm", "remember: notes")
        g(seed, "push", "-q", "--tags", self.remote, "main", BRANCH)
        self.mirror = os.path.join(self.root, "mirror.git")
        g(self.root, "clone", "-q", "--mirror", self.remote, self.mirror)
        self.writer = os.path.join(self.root, "writer")
        g(self.root, "clone", "-q", "-b", BRANCH, self.remote, self.writer)
        self.kaizen, self.commit = os.path.join(self.root, "kaizen"), "c" * 40
        os.mkdir(self.kaizen)
        self.guard_log = os.path.join(self.root, "guard.log")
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

    def key(self, blob=None, run=RUN):
        return f"delete/{BRANCH}/{NOTE}/{blob or self.blob}/{run}"

    def tip(self):
        return g(self.remote, "rev-parse", f"refs/heads/{BRANCH}")

    def refs(self):
        return dict(line.split() for line in g(self.remote, "for-each-ref", "--format=%(refname) %(objectname)").splitlines())

    def remote_blob(self, note_id):
        out = g(self.remote, "ls-tree", f"refs/heads/{BRANCH}", "--", self.path(note_id))
        return out.split()[2] if out else None

    def remote_file(self, path):
        return subprocess.run([REAL_GIT, "-C", self.remote, "cat-file", "blob", f"refs/heads/{BRANCH}:{path}"],
                              capture_output=True).stdout

    def writer_commit(self, files):
        g(self.writer, "pull", "-q", "--rebase", "origin", BRANCH)
        self.write(self.writer, files)
        g(self.writer, "add", "-A", "-f")
        g(self.writer, "commit", "-qm", "remember: a writer's note")
        g(self.writer, "push", "-q", "origin", f"HEAD:{BRANCH}")

    def before_guard(self, files):
        """GUARD_BEFORE for a writer that pushes `files` while the guard answers the first time."""
        spec = os.path.join(self.root, "race-files.json")
        with open(spec, "w") as handle:
            json.dump({k: v.decode() for k, v in files.items()}, handle)
        script = ("import json,os,subprocess as s,sys\nw,spec,b,g=sys.argv[1:5]\n"
                  "for p,t in json.load(open(spec)).items():\n"
                  "    os.makedirs(os.path.dirname(os.path.join(w,p)),exist_ok=True); open(os.path.join(w,p),'w').write(t)\n"
                  "s.run([g,'-C',w,'add','-A','-f'],check=True)\n"
                  "s.run([g,'-C',w,'commit','-qm','remember: racing writer'],check=True)\n"
                  "s.run([g,'-C',w,'push','-q','origin','HEAD:'+b],check=True)\n")
        return self.before_guard_runs([sys.executable, "-I", "-c", script, self.writer, spec, BRANCH, REAL_GIT])

    def before_guard_runs(self, command):
        """GUARD_BEFORE for a command run while the guard answers the first time."""
        path = os.path.join(self.root, "race.json")
        with open(path, "w") as handle:
            json.dump(command, handle)
        return {"GUARD_BEFORE": path}

    def guard_reply(self, override):
        path = os.path.join(self.root, "guard-reply.json")
        with open(path, "w") as handle:
            json.dump(override, handle)
        return {"GUARD_REPLY": path}

    def run(self, key=None, env=None, store=None, argv=None, extra=()):
        args = argv if argv is not None else \
            [key or self.key(), "--kaizen", self.kaizen, "--commit", self.commit, "--store", store or self.mirror]
        proc = subprocess.run([TOOL, *args, *extra], capture_output=True, timeout=300,
                              env=dict(BASE_ENV, HOME=self.root, GUARD_LOG=self.guard_log, **(env or {})))
        try:
            reply = json.loads(proc.stdout)
        except ValueError:
            reply = None
        return proc.returncode, reply, proc.stderr.decode()

    def guard_calls(self):
        if not os.path.exists(self.guard_log):
            return []
        with open(self.guard_log) as handle:
            return [json.loads(line) for line in handle]


class Case(unittest.TestCase):
    def assertNothingPushed(self, w, refs, code, reply, err, want, category):
        self.assertEqual((code, reply and reply["category"]), (want, category), (reply, err))
        self.assertEqual(w.refs(), refs)


class Deletes(Case):
    def test_deletes_the_note_and_every_relation_to_it(self):
        # A note mnemonic would not write, but that does not hold the note's id, is skipped, not refused
        flow = b"---\ntitle: Flow\nrelatedTo: [{id: unrelated-0000000f, type: related-to}]\n---\nBody\n"
        notes, forgotten = fixtures("notes"), fixtures("forgotten")
        for layout in (DIR, "notes"):
            with self.subTest(layout=layout):
                w = World(dict(notes, **{"flow-form-00000012": flow}), layout=layout)
                g(w.mirror, "tag", "only-in-the-mirror")
                before, refs = w.tip(), w.refs()
                code, reply, err = w.run()
                self.assertEqual((code, reply["decision"], reply["related"]), (0, "deleted", 6), (reply, err))
                commit = w.tip()
                self.assertEqual(reply["commit"], commit)
                self.assertEqual(g(w.remote, "rev-parse", f"{commit}^@"), before)
                self.assertEqual({r: v for r, v in w.refs().items() if refs.get(r) != v}, {f"refs/heads/{BRANCH}": commit})
                self.assertEqual(set(w.refs()), set(refs))
                self.assertIsNone(w.remote_blob(NOTE))
                for note_id, data in dict(notes, **forgotten).items():
                    if note_id != NOTE:
                        self.assertEqual(w.remote_file(w.path(note_id)), data, note_id)
                message = g(w.remote, "log", "-1", "--format=%B", commit)
                self.assertTrue(message.startswith("forget: Deleting: a note's title, long enough that mnemonic's writer "
                                                   "folds it across more than one line of YAML\n"), message)
                trailers = g(w.remote, "log", "-1", "--format=%(trailers:only,unfold)", commit).splitlines()
                self.assertEqual(trailers, [f"Kaizen-Delete: {NOTE}", f"Kaizen-Run: {RUN}", f"Kaizen-Action: {w.key()}"])

    def test_only_a_mirror_is_taken(self):
        w = World()
        refs = w.refs()
        bare, clone = os.path.join(w.root, "bare.git"), os.path.join(w.root, "clone")
        g(w.root, "clone", "-q", "--bare", w.remote, bare)
        g(w.root, "clone", "-q", "-b", BRANCH, w.remote, clone)
        for store in (bare, clone, os.path.join(w.root, "missing")):
            with self.subTest(store=store):
                code, reply, err = w.run(store=store)
                self.assertNothingPushed(w, refs, code, reply, err, 2, "store-not-a-mirror")


class Receipt(Case):
    def test_a_rerun_finds_the_earlier_delete(self):
        w = World()
        code, reply, err = w.run()
        self.assertEqual(code, 0, (reply, err))
        deleted = reply["commit"]
        w.writer_commit({w.path("later-00000013"): b"---\ntitle: Later\n---\nLater\n"})
        refs = w.refs()
        code, reply, err = w.run()
        self.assertNothingPushed(w, refs, code, reply, err, 10, "found")
        self.assertEqual(reply["commit"], deleted)
        self.assertEqual(w.guard_calls()[-1]["--found"], deleted)


class Push(Case):
    def test_a_branch_that_moved_meanwhile_is_judged_again(self):
        w = World()
        code, reply, err = w.run(env=w.before_guard({w.path("racing-00000014"): "---\ntitle: Racing\n---\nRacing\n".encode()}))
        self.assertEqual((code, reply["category"], reply["attempts"]), (0, "deleted", 2), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        self.assertIsNotNone(w.remote_blob("racing-00000014"))
        self.assertEqual(len(w.guard_calls()), 2)

    def test_a_note_changed_meanwhile_is_not_deleted(self):
        w = World()
        changed = fixtures("notes")[NOTE] + b"An edit.\n"
        code, reply, err = w.run(env=w.before_guard({w.path(NOTE): changed}))
        self.assertEqual((code, reply["refusal"], reply["attempts"]), (12, "blob-changed", 2), (reply, err))
        self.assertEqual(w.remote_file(w.path(NOTE)), changed)

    def test_a_branch_rewound_meanwhile_is_not_pushed_past(self):
        w = World()
        main = g(w.remote, "rev-parse", "refs/heads/main")
        rewind = [REAL_GIT, "-C", w.remote, "update-ref", f"refs/heads/{BRANCH}", main]
        code, reply, err = w.run(env=w.before_guard_runs(rewind))
        self.assertEqual((code, reply["refusal"], reply["attempts"]), (12, "blob-changed", 2), (reply, err))
        self.assertEqual(w.tip(), main)

    def test_a_push_the_remote_refuses_is_an_error(self):
        w = World()
        hook = os.path.join(w.remote, "hooks", "pre-receive")
        with open(hook, "w") as handle:
            handle.write("#!/bin/sh\nexit 1\n")
        os.chmod(hook, 0o755)
        refs = w.refs()
        code, reply, err = w.run()
        self.assertNothingPushed(w, refs, code, reply, err, 1, "push-refused")


class Guard(Case):
    def test_refusals(self):
        cases = [({"code": 12, "reply": {"decision": "refuse", "terminal": True, "step": 3, "refusal": "kept-on-purpose"}},
                  12, "kept-on-purpose"),
                 ({"code": 11, "reply": {"decision": "refuse", "holds": ["pull-request/kaizen/1"]}}, 11,
                  "held-by-pull-request"),
                 ({"code": 11, "reply": {"decision": "refuse", "conflict": True}}, 11, "copies-disagree"),
                 ({"code": 2, "reply": {"decision": "invalid", "terminal": None}}, 2, "guard-invalid")]
        w = World()
        refs = w.refs()
        for override, want, category in cases:
            with self.subTest(category=category):
                code, reply, err = w.run(env=w.guard_reply(override))
                self.assertNothingPushed(w, refs, code, reply, err, want, category)

    def test_a_reply_that_fails_a_check_is_an_error(self):
        w = World()
        cases = {"exit code not the decision's": {"code": 11},
                 "found exiting 0": {"code": 0, "reply": {"decision": "found", "receipt": "a" * 40}},
                 "another key": {"reply": {"key": w.key(run="2026-12-07.1")}},
                 "not JSON": {"raw": "act\n", "code": 0}}
        refs = w.refs()
        for name, override in cases.items():
            with self.subTest(name):
                code, reply, err = w.run(env=w.guard_reply(override))
                self.assertNothingPushed(w, refs, code, reply, err, 1, "guard-reply-unexpected")
        with self.subTest("act for a blob the head does not hold"):
            other = "1" * 40
            code, reply, err = w.run(key=w.key(blob=other), env=w.guard_reply(
                {"code": 0, "reply": {"decision": "act", "terminal": False, "step": None, "refusal": None}}))
            self.assertNothingPushed(w, refs, code, reply, err, 1, "guard-reply-unexpected")
        with self.subTest("act with an earlier delete found"):
            self.assertEqual(w.run()[0], 0)
            refs = w.refs()
            code, reply, err = w.run(env=w.guard_reply({"code": 0, "reply": {"decision": "act", "receipt": None}}))
            self.assertNothingPushed(w, refs, code, reply, err, 1, "guard-reply-unexpected")


class Notes(Case):
    def test_a_note_naming_it_in_another_form_is_refused(self):
        flow = f"---\ntitle: Flow\nrelatedTo: [{{id: {NOTE}, type: related-to}}]\n---\nBody\n".encode()
        w = World(dict(fixtures("notes"), **{"flow-form-00000012": flow}))
        refs = w.refs()
        code, reply, err = w.run()
        self.assertNothingPushed(w, refs, code, reply, err, 1, "related-form-unknown")

    def test_a_control_character_in_a_front_matter_naming_it_is_refused(self):
        text = f"---\ntitle: A\u0085B\nrelatedTo:\n  - id: {NOTE}\n    type: related-to\n---\nBody\n".encode()
        w = World(dict(fixtures("notes"), **{"carriage-return-00000015": text}))
        refs = w.refs()
        code, reply, err = w.run()
        self.assertNothingPushed(w, refs, code, reply, err, 1, "related-form-unknown")

    def test_a_note_at_both_paths_or_not_a_file_is_refused(self):
        note = fixtures("notes")[NOTE]
        both = World(raw={f"notes/{NOTE}.md": note})
        link = World({k: v for k, v in fixtures("notes").items() if k != NOTE})
        os.symlink("elsewhere.md", os.path.join(link.writer, link.path(NOTE)))
        g(link.writer, "add", "-A", "-f")
        g(link.writer, "commit", "-qm", "a link")
        g(link.writer, "push", "-q", "origin", f"HEAD:{BRANCH}")
        link.blob = "2" * 40
        for w, category in ((both, "note-at-both-paths"), (link, "note-path-not-a-file")):
            with self.subTest(category):
                refs = w.refs()
                code, reply, err = w.run()
                self.assertNothingPushed(w, refs, code, reply, err, 1, category)


class Input(Case):
    def test_the_callers_git_variables_reach_no_git_call(self):
        w = World()
        decoy = os.path.join(w.root, "decoy")
        g(w.root, "init", "-q", "-b", "main", decoy)
        code, reply, err = w.run(env={
            "GIT_DIR": os.path.join(decoy, ".git"), "GIT_WORK_TREE": decoy,
            "GIT_INDEX_FILE": os.path.join(decoy, ".git", "index"), "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "remote.origin.url", "GIT_CONFIG_VALUE_0": decoy})
        self.assertEqual((code, reply["category"]), (0, "deleted"), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        names = w.guard_calls()[-1]["git_env"]
        self.assertFalse({"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG_COUNT"} & set(names), names)
        self.assertIn("GIT_AUTHOR_NAME", names)

    def test_invalid_input(self):
        w = World()
        refs = w.refs()
        common = ["--kaizen", w.kaizen, "--store", w.mirror]
        for args in ([], [w.key(), "--kaizen", w.kaizen, "--commit", w.commit],
                     [w.key(run="kaizen"), "--commit", w.commit, *common],
                     [w.key().replace("ws/proj", "Ws/Proj"), "--commit", w.commit, *common],
                     [w.key(), "--commit", "HEAD", *common]):
            with self.subTest(args=args):
                code, reply, err = w.run(argv=args)
                self.assertEqual((code, reply["decision"]), (2, "invalid"), (reply, err))
        self.assertEqual(w.refs(), refs)


class RealGuard(Case):
    """The real `lifecycle.py may-delete`, from a clone of the Kaizen checkout MEMORY_DELETE_KAIZEN at its HEAD, with
    dispositions of the test note added. Skipped without it. uv runs offline, from its cache."""

    @classmethod
    def setUpClass(cls):
        cls.source = os.environ.get("MEMORY_DELETE_KAIZEN")
        if not cls.source:
            raise unittest.SkipTest("MEMORY_DELETE_KAIZEN is not set")

    @staticmethod
    def disposition(w, run):
        key = hashlib.sha256(f"{BRANCH}:{NOTE}".encode()).hexdigest()[:12]
        lines = [
            "note:", f"  key: n-{key}", f"  branch: {BRANCH}", f"  id: {NOTE}", f"  path: {w.path(NOTE)}",
            f"  blob: {w.blob}", f"run: {run}", f"night: {run.split('.')[0]}", "verdict:", f"  id: {NOTE}",
            f"  branch: {BRANCH}", f"  path: {w.path(NOTE)}", f"  blob: {w.blob}", "  judgement: delete",
            "  misfiled: false", "  fix-failed: false", "  related: []", "  confidence: high",
            "  reason: The advice in this test note is no longer true.", "  lessons:", f"    - {NOTE}#1",
            "lessons:", f"  - id: {NOTE}#1", "    state: drop", "    evidence:", "      - part: The advice in this test note",
            "        source: verdict", "        quote: no longer true", "intents:", "  - kind: delete",
            f"    key: delete/{BRANCH}/{NOTE}/{w.blob}/{run}"]
        return "\n".join(lines) + "\n"

    def run_real(self, w, runs):
        repo = os.path.join(w.root, "kaizen-real")
        g(w.root, "clone", "-q", "--no-hardlinks", self.source, repo)
        g(repo, "checkout", "-q", "--detach", g(self.source, "rev-parse", "HEAD"))
        key = hashlib.sha256(f"{BRANCH}:{NOTE}".encode()).hexdigest()[:12]
        w.write(repo, {f"records/nightly-memory/dispositions/n-{key}/{run}.yml": self.disposition(w, run).encode()
                       for run in runs})
        g(repo, "add", "-A")
        g(repo, "commit", "-qm", "test: dispositions")
        w.kaizen, w.commit = os.path.realpath(repo), g(repo, "rev-parse", "HEAD")
        pulls = os.path.join(w.root, "pulls.json")
        with open(pulls, "w") as handle:
            handle.write("{}")
        path = os.pathsep.join(p for p in BASE_ENV["PATH"].split(os.pathsep) if p != STUB_GUARD)
        cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True).stdout.strip()
        env = {"PATH": path, "UV_OFFLINE": "1", "UV_CACHE_DIR": cache}
        return lambda: w.run(extra=["--pulls", pulls], env=env)

    def test_acts_then_finds_its_delete(self):
        w = World()
        run = self.run_real(w, [RUN])
        code, reply, err = run()
        self.assertEqual((code, reply["category"]), (0, "deleted"), (reply, err))
        self.assertIsNone(w.remote_blob(NOTE))
        code, reply, err = run()
        self.assertEqual((code, reply["category"], reply["commit"]), (10, "found", w.tip()), (reply, err))

    def test_superseded(self):
        w = World()
        refs = w.refs()
        code, reply, err = self.run_real(w, [RUN, "2026-12-07.1"])()
        self.assertNothingPushed(w, refs, code, reply, err, 12, "superseded")


if __name__ == "__main__":
    unittest.main()
