#!/usr/bin/python3 -I
"""Checks the private file of a request: that a launcher which dies at any step leaves none that no run knows of, that a run
reads and deletes its own and nothing else, and what the operator is told.

    tests/conversation-withdrawal/launcher.py

Stand-ins take the place of Dagu, of the kaizen code and of the notifications, so nothing outside a temporary folder is read
or written. All values are made up. The whole workflow is checked by whole.py.
"""
from contextlib import suppress
import fcntl
import json
import os
from pathlib import Path
import pty
import signal
import subprocess
import tempfile
import threading
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin" / "conversation-withdrawal"
VALUE = "made up Orchard/9$ value"

# Dagu keeps each run as a file with its state. $DIE names a command, and whether the launcher dies before Dagu acts on it or
# after it. $ANSWER is what `enqueue` does: with `late` the run comes to its end before the answer, with `unheard` it does and
# its notification fails, and with `stopped` it is stopped before. $SILENT is how many times `status` fails first. With $ENDS a run is done, by the real step, when the
# launcher waits for it and has asked the loader to stop $STOPS times.
DAGU = """#!/usr/bin/python3 -I
import json, os, pathlib, signal, subprocess, sys
runs, command, arguments = pathlib.Path(os.environ["RUNS"]), sys.argv[1], sys.argv[2:]
with open(runs.parent / "calls", "a") as calls:
    print(json.dumps(sys.argv[1:]), file=calls)
def die(when):
    if os.environ.get("DIE") == f"{when} {command}":
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit()
run = runs / (arguments[arguments.index("--run-id") + 1] if "--run-id" in arguments else "none")
die("before")
if command in ("enqueue", "retry"):
    answer = os.environ.get("ANSWER", "yes")
    if answer != "refused":
        run.write_text("queued")
    ends = {"late": ("run", "tell"), "unheard": ("run",), "stopped": ("tell",)}.get(answer)
    if ends:
        for done in ends:
            subprocess.run([os.environ["COMMAND"], done], env={**os.environ, "DAG_RUN_ID": run.name}, stderr=subprocess.DEVNULL)
        run.write_text("aborted" if answer == "stopped" else "failed")
        answer = "yes"
    die("after")
    sys.exit(answer != "yes")
if command == "status":
    asked = [json.loads(call)[0] for call in open(runs.parent / "calls")].count("status")
    if asked <= int(os.environ.get("SILENT", "0")):
        sys.exit("Error: made up trouble")
    if not run.exists():
        sys.exit(f"Error: dag-run ID not found: {run.name}")
    others = [one for one in (json.loads(call)[0] for call in open(runs.parent / "calls")) if one != "status"]
    waits = others[-1] == "stop" and others.count("stop") >= int(os.environ.get("STOPS", "1"))
    if run.read_text() == "queued" and "ENDS" in os.environ and waits:
        with open(runs.parent / "printed", "w") as printed, open(runs.parent / "said", "w") as said:
            step = subprocess.run([os.environ["COMMAND"], "run"], env={**os.environ, "DAG_RUN_ID": run.name}, stdout=printed, stderr=said)
        run.write_text("failed" if step.returncode else "succeeded")
    print(json.dumps({"status": run.read_text(), "steps": [{"stdout": str(runs.parent / "printed"), "stderr": str(runs.parent / "said")}]}))
die("after")
"""
# The kaizen code notes each value that it is given. $CODE is how it ends.
WITHDRAW = """import json, os, pathlib, sys, time
value = sys.stdin.buffer.read().decode().strip()
if "--check" in sys.argv:
    print(json.dumps({} if len(value) > 7 else {"fault": {"what": "WithdrawFault: the value is made up as too short"}}))
    sys.exit(len(value) < 8)
with open(pathlib.Path(os.environ["RUNS"]).parent / "withdrawn", "a") as withdrawn:
    print(value, file=withdrawn)
time.sleep(float(os.environ.get("SECONDS", "0")))
end = int(os.environ.get("CODE", "0"))
if end == 2:
    sys.exit("conversation-loader-turn: made up reason")
print(json.dumps({"withdrawal": 7, "sessions hidden": 2, **({"fault": {"what": "WithdrawFault: the value is hidden and still on the disk"}} if end else {})}))
sys.exit(end)
"""
UV = """#!/bin/sh
[ "$DIE" = "before check" ] && kill -9 $PPID && exit
while [ "${1##*/}" != withdraw.py ]; do shift; done
exec /usr/bin/python3 -I "$@"
"""


class Steps:
    """Stands in for `os` and calls `other` just before the call number `at`, so that something else happens between two steps."""

    def __init__(self, at, other):
        self.at, self.other, self.calls = at, other, []

    def __getattr__(self, name):
        found = getattr(os, name)
        if not callable(found):
            return found

        def step(*arguments, **named):
            self.calls.append(name)
            if len(self.calls) == self.at:
                self.other()
            return found(*arguments, **named)
        return step


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runs, self.inbox, stand_ins = self.folder / "runs", self.folder / "state" / "withdrawals", self.folder / "bin"
        code = self.folder / "kaizen" / "conversations" / "loader"
        for folder in (self.runs, stand_ins, code):
            folder.mkdir(parents=True)
        (code / "withdraw.py").write_text(WITHDRAW)
        # The step and the notification as the workflow calls them, but for the waits, which are short.
        (code.parent / "conversation-withdrawal").write_text(COMMAND.read_text().replace("FILE_COMES = 30 ", "FILE_COMES = 0.3 ").replace("DAGU_SAYS = 20 ", "DAGU_SAYS = 1 "))
        (code.parent / "conversation-withdrawal").chmod(0o755)
        for name, text in {"dagu": DAGU, "uv": UV, "notify-send": f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {self.folder}/told\n"}.items():
            (stand_ins / name).write_text(text)
            (stand_ins / name).chmod(0o755)
        self.environment = {"PATH": f"{stand_ins}:/usr/bin:/bin", "RUNS": str(self.runs), "COMMAND": str(code.parent / "conversation-withdrawal"), "KAIZEN": str(self.folder / "kaizen"),
                            "CONVERSATION_STORE_STATE": str(self.folder / "state")}

    def command(self, *arguments, value=VALUE, command=COMMAND, **environment):
        done = subprocess.run([command, *arguments], input=value, capture_output=True, text=True, timeout=60, env={**self.environment, **environment})
        self.assertNotIn("Orchard", done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        return done

    def step(self, request, **environment):
        """The step of the workflow, for this run."""
        return subprocess.run([self.environment["COMMAND"], "run"], capture_output=True, text=True, timeout=60, env={**self.environment, "DAG_RUN_ID": request, **environment})

    def files(self):
        """The requests that hold a value."""
        return sorted(file.name for file in self.inbox.iterdir() if file.is_symlink() or file.lstat().st_size) if self.inbox.exists() else []

    def withdrawn(self):
        return (self.folder / "withdrawn").read_text().splitlines() if (self.folder / "withdrawn").exists() else []

    def known(self):
        return sorted(run.name for run in self.runs.iterdir())

    def request(self, value=VALUE):
        """A request that is in the inbox while its run has not begun."""
        self.assertEqual(self.command(value=value, DIE="before stop").returncode, -signal.SIGKILL)
        return self.files()[-1]


class Launching(LauncherTest):
    def test_a_value_reaches_its_run_and_nothing_is_left(self):
        done = self.command(ENDS="1", value=f"  {VALUE}\n")
        self.assertEqual((done.returncode, self.files(), self.withdrawn()), (0, [], [VALUE]))
        self.assertIn("Withdrawal 7. 2 sessions are hidden", done.stdout)
        calls = [json.loads(line) for line in (self.folder / "calls").read_text().splitlines()]
        self.assertEqual([call[0] for call in calls][:2], ["enqueue", "stop"])
        self.assertTrue(calls[1][-1].endswith("/dags/conversation-loader.yml"))
        self.assertNotIn("Orchard", json.dumps(calls))
        self.assertEqual(oct(self.inbox.stat().st_mode)[-3:], "700")

    def test_a_loader_that_begins_while_the_run_is_queued_is_stopped_too(self):
        """Dagu's schedule starts it, which does not wait for the queue. The run stays queued behind it."""
        done = self.command(ENDS="1", STOPS="2")
        self.assertEqual((done.returncode, self.files(), self.withdrawn()), (0, [], [VALUE]), done.stderr)

    def test_a_value_typed_in_a_terminal_is_not_shown(self):
        child, terminal = pty.fork()
        if child == 0:
            os.execve(COMMAND, [COMMAND], {**self.environment, "ENDS": "1"})
        shown = b""
        while b"which is not shown: " not in shown:
            shown += os.read(terminal, 1000)
        os.write(terminal, VALUE.encode() + b"\n")
        with suppress(OSError):         # what reading gives once the command has ended
            while more := os.read(terminal, 1000):
                shown += more
        self.assertEqual((os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), self.withdrawn(), self.files()), (0, [VALUE], []))
        self.assertIn(b"2 sessions are hidden", shown)
        self.assertNotIn(b"Orchard", shown)

    def test_a_launcher_that_dies_leaves_no_file_without_a_run(self):
        """Before and after each step: the check, the submission, the name of the file, the stop of the loader, the wait."""
        for die, has_run, has_file in (("before check", 0, 0), ("before enqueue", 0, 0), ("after enqueue", 1, 0), ("before stop", 1, 1), ("after stop", 1, 1),
                                       ("before status", 1, 1), ("after status", 1, 1)):
            with self.subTest(die=die):
                self.doCleanups()
                self.setUp()
                self.assertEqual(self.command(DIE=die).returncode, -signal.SIGKILL)
                self.assertEqual((len(self.known()), len(self.files())), (has_run, has_file))
                self.assertLessEqual(set(self.files()), set(self.known()))
                for run in self.known():
                    step = self.step(run)
                    self.assertEqual((step.returncode, self.files(), self.withdrawn()), (0, [], [VALUE]) if has_file else (1, [], []))
                    if not has_file:
                        self.assertIn("there is no value for this run, so nothing was withdrawn. Give the value again", step.stderr)

    def test_an_answer_that_is_no_plain_yes(self):
        """Dagu refused the run, took it and failed to say so, or does not answer at all."""
        done = self.command(ANSWER="refused", ENDS="1")
        self.assertEqual((done.returncode, self.known(), self.files()), (1, [], []))
        self.assertIn("nothing was withdrawn, and the value was not kept", done.stderr)
        self.assertIn("Give the value again", done.stderr)
        for silent in (0, 1, 4):
            with self.subTest(silent=silent):
                (self.folder / "calls").unlink()
                done = self.command(ANSWER="unclear", ENDS="1", SILENT=str(silent))
                self.assertEqual((done.returncode, self.files(), self.withdrawn()), (0, [], [VALUE]), done.stderr)
                (self.folder / "withdrawn").unlink()

    def test_an_answer_that_never_comes(self):
        """The launcher gives up while the run still waits."""
        done = self.command(ANSWER="unclear", SILENT="1000", command=self.environment["COMMAND"])
        self.assertEqual((done.returncode, len(self.known()), self.files()), (1, 1, []))
        self.assertIn("Give the value again", done.stderr)
        self.assertEqual((self.step(self.known()[0]).returncode, self.withdrawn()), (1, []))

    def test_a_run_that_waits_no_longer_gets_no_file(self):
        """It gave up, or was stopped, before the launcher heard that Dagu has it. The launcher goes on, or dies at any step."""
        for answer in ("late", "unheard", "stopped"):
            for die in (None, "after enqueue", "before stop", "after stop"):
                with self.subTest(answer=answer, die=die):
                    self.doCleanups()
                    self.setUp()
                    done = self.command(ANSWER=answer, **({"DIE": die} if die else {}))
                    self.assertEqual(self.files(), [])
                    if answer != "unheard":
                        self.assertIn("It holds no value. Give the value again", (self.folder / "told").read_text())
                    self.assertEqual(self.command("waiting").stdout, "No request holds a value.\n")
                    if die == "after enqueue":
                        continue
                    self.assertEqual((done.returncode, list(self.inbox.iterdir())), (1, []))
                    self.assertIn("nothing was withdrawn, and the value was not kept", done.stderr)
                    self.assertIn("Give the value again", done.stderr)

    def test_only_one_of_the_two_has_the_name(self):
        """The file gets its name before each step in which the run takes it, and after the last. The name is given in one step, so
        there is no other order of the two. Either the run finds that nothing comes, and the name is refused to the file, or
        the file has it, and the run finds the value."""
        code = {"__name__": "made up", "__file__": str(COMMAND)}
        exec(compile(COMMAND.read_text(), str(COMMAND), "exec"), code)
        self.inbox.mkdir(parents=True, mode=0o700)
        folder, ends, at, last = os.open(self.inbox, os.O_RDONLY), [], 0, False
        self.addCleanup(os.close, folder)
        while not last:
            at, request, named = at + 1, str(uuid.uuid4()), []
            file = os.open(self.inbox, os.O_TMPFILE | os.O_WRONLY, 0o600)
            os.write(file, b"value")

            def name():
                try:
                    os.link(f"/proc/self/fd/{file}", request, dst_dir_fd=folder, follow_symlinks=True)
                    named.append(True)
                except FileExistsError:
                    named.append(False)
            code["os"] = steps = Steps(at, name)
            handles = os.listdir("/proc/self/fd")
            nothing = code["nothing_comes"](folder, request)
            last = not named
            if last:
                name()
            code["os"] = os
            with self.subTest(before=steps.calls[at - 1:at] or "the end"):
                self.assertEqual(named, [not nothing])
                self.assertEqual((self.inbox / request).read_bytes(), b"" if nothing else b"value")
                self.assertEqual(code["holds_value"](folder, request), not nothing)
                self.assertEqual(os.listdir("/proc/self/fd"), handles)
            os.close(file)
            ends.append(nothing)
        self.assertEqual(set(ends), {True, False})

    def test_a_value_that_is_refused_is_never_submitted(self):
        done = self.command(value="Orchard")
        self.assertEqual((done.returncode, self.known(), self.files()), (1, [], []))
        self.assertIn("nothing was withdrawn: the value is made up as too short", done.stderr)

    def test_without_the_code_the_value_is_not_even_read(self):
        done = self.command(KAIZEN=str(self.folder / "nowhere"))
        self.assertEqual((done.returncode, self.known(), self.files()), (1, [], []))
        self.assertIn("It comes to main when the conversation store goes live", done.stderr)


class Requests(LauncherTest):
    def test_a_run_that_fails_keeps_its_value_and_says_how_to_go_on(self):
        for environment, reason in (({"CODE": "1"}, "But the value is hidden and still on the disk"), ({"CODE": "2"}, "The value was not withdrawn: the withdrawal did not finish")):
            with self.subTest(reason=reason):
                done = self.command(ENDS="1", **environment)
                self.assertEqual((done.returncode, len(self.files())), (1, 1))
                request, = self.files()
                for words in (reason, "The request still holds the value", f"`{COMMAND} retry {request}`", f"`{COMMAND} discard {request}`"):
                    self.assertIn(words, done.stderr)
                self.assertEqual(self.command("waiting").stdout, f"{request}  its run is failed\n")
                self.command("tell", DAG_RUN_ID=request)
                self.assertIn(f"It still holds the value: `{COMMAND} retry {request}`", (self.folder / "told").read_text())
                done = self.command("retry", request, ENDS="1")
                self.assertEqual((done.returncode, self.files()), (0, []), done.stderr)
                self.assertEqual(self.command("waiting").stdout, "No request holds a value.\n")

    def test_the_withdrawal_has_the_lock_and_ends_with_the_run(self):
        """The lock is a file that is open in the step. It is held until the withdrawal itself has ended, and that ends when the
        step is asked to."""
        for ask in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(ask=ask):
                request = self.request()
                (lock := self.folder / "lock").touch()
                held = os.open(lock, os.O_RDWR)
                fcntl.flock(held, fcntl.LOCK_EX)
                (began := self.folder / "withdrawn").unlink(missing_ok=True)
                step = subprocess.Popen([self.environment["COMMAND"], "run"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=[held],
                                        env={**self.environment, "DAG_RUN_ID": request, "SECONDS": "2"})
                os.close(held)
                while not began.exists():
                    time.sleep(0.01)
                start = time.monotonic()
                step.send_signal(ask)
                step.wait()
                other = os.open(lock, os.O_RDWR)
                if ask == signal.SIGKILL:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(other, fcntl.LOCK_EX)
                taken = time.monotonic() - start
                self.assertLess(taken, 1) if ask == signal.SIGTERM else self.assertGreater(taken, 1)
                os.close(other)
                step.communicate()
                self.assertIn(request, self.files())

    def test_a_request_can_be_discarded_when_its_run_has_ended(self):
        request = self.request()
        self.assertEqual(self.command("discard", request).returncode, 1)        # its run is in the queue
        self.assertEqual(self.files(), [request])
        (self.runs / request).write_text("failed")
        self.assertEqual((self.command("discard", request).returncode, self.files()), (0, []))
        self.assertEqual(self.command("discard", request).returncode, 1)
        self.command("tell", DAG_RUN_ID=request)
        self.assertIn("It holds no value. Give the value again", (self.folder / "told").read_text())

    def test_the_next_launcher_names_the_requests_that_wait(self):
        request = self.request()
        (self.runs / request).write_text("aborted")
        self.assertIn(f"earlier requests still hold a value. See `{COMMAND} waiting`: {request}", self.command(ENDS="1").stderr)

    def test_a_run_reads_and_deletes_its_own_file_alone(self):
        """Whatever else has the name of a request, or is where a name could lead, is left as it was."""
        kept, own = self.request(), str(uuid.uuid4())
        outside, name = self.folder / "outside", self.inbox / own
        outside.write_text(VALUE)
        outside.chmod(0o600)

        def open_to_others():
            name.write_text(VALUE)
            name.chmod(0o640)
        for request, make in {
                f"../{outside.name}": None, f"../../{outside.name}": None, str(outside): None, "": None, ".": None, kept.upper(): None, f"{kept}/": None, f"./{kept}": None,
                f"{{{kept}}}": None, kept.replace("-", ""): None, f"{kept}\n": None, own: lambda: name.symlink_to(outside), f"{own}": lambda: name.symlink_to(self.inbox / kept)}.items():
            self.refused(request, make, name, kept, outside)
        for make in (lambda: name.symlink_to(outside), lambda: os.link(outside, name), lambda: os.mkfifo(name, 0o600), name.mkdir, open_to_others):
            self.refused(own, make, name, kept, outside)
        self.assertEqual((self.step(kept).returncode, self.files(), self.withdrawn()), (0, [], [VALUE]))

    def refused(self, request, make, name, kept, outside):
        if make:
            make()
        with self.subTest(request=request, made=name.lstat().st_mode if make else None):
            for command in ("run", "discard", "retry"):
                done = self.step(request) if command == "run" else self.command(command, request)
                self.assertEqual((done.returncode, self.withdrawn()), (1, []), done.stderr)
                self.assertRegex(done.stderr, "this is not the id of a request|It was left alone")
            self.assertTrue((self.inbox / kept).is_file() and outside.is_file() and (make is None or os.path.lexists(name)))
        if make:
            name.rmdir() if name.is_dir() and not name.is_symlink() else name.unlink()

    def test_an_inbox_that_others_can_open_is_not_used(self):
        request = self.request()
        self.inbox.chmod(0o750)
        step = self.step(request)
        self.assertEqual((step.returncode, self.withdrawn(), self.files()), (1, [], [request]))
        self.assertIn("with the mode 0700", step.stderr)
        self.assertEqual((self.command().returncode, self.files()), (1, [request]))


if __name__ == "__main__":
    unittest.main()
