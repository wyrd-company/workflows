#!/usr/bin/python3 -I
"""Checks the private file of a request: that a launcher which dies at any step leaves none that no run knows of, that a run
reads and deletes its own and nothing else, and what the operator is told.

    tests/conversation-withdrawal/launcher.py

Stand-ins take the place of Dagu, of the kaizen code, of OpenBao and of the notifications, so nothing outside a temporary
folder is read or written. All values are made up. The whole workflow is checked by whole.py.
"""
from contextlib import suppress
import json
import os
from pathlib import Path
import pty
import signal
import subprocess
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin" / "conversation-withdrawal"
VALUE = "made up Orchard/9$ value"

# Dagu keeps each run as a file with its state. $DIE names a command, and whether the launcher dies before Dagu acts on it or
# after it. $ANSWER is what `enqueue` does. With $ENDS a run is done, by the real step, when the launcher waits for it.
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
    die("after")
    sys.exit(answer != "yes")
if command == "status":
    if os.environ.get("ANSWER") == "silent":
        sys.exit("Error: made up trouble")
    if not run.exists():
        sys.exit(f"Error: dag-run ID not found: {run.name}")
    waits = [json.loads(call)[0] for call in open(runs.parent / "calls")][-2] in ("stop", "status")
    if run.read_text() == "queued" and "ENDS" in os.environ and waits:
        with open(runs.parent / "printed", "w") as printed, open(runs.parent / "said", "w") as said:
            step = subprocess.run([os.environ["COMMAND"], "run"], env={**os.environ, "DAG_RUN_ID": run.name}, stdout=printed, stderr=said)
        run.write_text("failed" if step.returncode else "succeeded")
    print(json.dumps({"status": run.read_text(), "steps": [{"stdout": str(runs.parent / "printed"), "stderr": str(runs.parent / "said")}]}))
die("after")
"""
# The kaizen code notes each value that it is given. $CODE is how it ends.
WITHDRAW = """import json, os, pathlib, sys
value = sys.stdin.buffer.read().decode().strip()
if "--check" in sys.argv:
    print(json.dumps({} if len(value) > 7 else {"fault": {"what": "WithdrawFault: the value is made up as too short"}}))
    sys.exit(len(value) < 8)
with open(pathlib.Path(os.environ["RUNS"]).parent / "withdrawn", "a") as withdrawn:
    print(value, file=withdrawn)
end = int(os.environ.get("CODE", "0"))
print(json.dumps({"withdrawal": 7, "sessions hidden": 2, **({"fault": {"what": "WithdrawFault: the value is hidden and still on the disk"}} if end else {})}))
sys.exit(end)
"""
UV = """#!/bin/sh
[ "$DIE" = "before check" ] && kill -9 $PPID && exit
while [ "${1##*/}" != withdraw.py ]; do shift; done
exec /usr/bin/python3 -I "$@"
"""


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runs, self.inbox, stand_ins = self.folder / "runs", self.folder / "state" / "withdrawals", self.folder / "bin"
        code = self.folder / "kaizen" / "conversations" / "loader"
        for folder in (self.runs, stand_ins, code):
            folder.mkdir(parents=True)
        (code / "withdraw.py").write_text(WITHDRAW)
        for name, text in {"dagu": DAGU, "uv": UV, "bao": "#!/bin/sh\n[ -z \"$NO_SECRET\" ] && echo made-up\n",
                           "notify-send": f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {self.folder}/told\n"}.items():
            (stand_ins / name).write_text(text)
            (stand_ins / name).chmod(0o755)
        self.environment = {"PATH": f"{stand_ins}:/usr/bin:/bin", "RUNS": str(self.runs), "COMMAND": str(COMMAND), "KAIZEN": str(self.folder / "kaizen"),
                            "CONVERSATION_STORE_STATE": str(self.folder / "state")}

    def command(self, *arguments, value=VALUE, **environment):
        done = subprocess.run([COMMAND, *arguments], input=value, capture_output=True, text=True, timeout=60, env={**self.environment, **environment})
        self.assertNotIn("Orchard", done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        return done

    def step(self, request, **environment):
        """The step of the workflow, for this run. The wait for a file is cut short."""
        text = COMMAND.read_text().replace("FILE_COMES = 30", "FILE_COMES = 0.3")
        (step := self.folder / "step").write_text(text)
        step.chmod(0o755)
        return subprocess.run([step, "run"], capture_output=True, text=True, timeout=60, env={**self.environment, "DAG_RUN_ID": request, **environment})

    def files(self):
        return sorted(os.listdir(self.inbox)) if self.inbox.exists() else []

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
        done = self.command(ANSWER="silent", ENDS="1")
        self.assertEqual((done.returncode, len(self.known()), self.files()), (1, 1, []))
        self.assertIn("Give the value again", done.stderr)
        self.assertEqual(self.step(self.known()[0]).returncode, 1)
        done = self.command(ANSWER="unclear", ENDS="1")
        self.assertEqual((done.returncode, self.files(), self.withdrawn()), (0, [], [VALUE]))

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
        for environment, reason in (({"CODE": "1"}, "But the value is hidden and still on the disk"), ({"NO_SECRET": "1"}, "The value was not withdrawn: the password of conversations_writer cannot be read")):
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
