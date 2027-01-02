"""Withdraws made-up values through the whole workflow: the launcher, Dagu, the kaizen code and ClickHouse, all of them local
and of this test alone. Then it looks for the values in all that Dagu wrote, in the arguments and the environment of every
process, in what was printed and sent, and in the server's log.

Run by run.sh, which says what it needs. The made-up loader holds the queue and the lock as the real one does, which also has
its turn in one test.
"""
from contextlib import suppress
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

ROOT, KAIZEN = Path(__file__).resolve().parents[2], Path(os.environ["KAIZEN"]).resolve()
sys.path.insert(0, str(KAIZEN / "conversations" / "tests"))
import publishing  # noqa: E402
from publishing import asked  # noqa: E402

DAGU = shutil.which("dagu")
WORD = f"orchard{uuid.uuid4().hex}"        # each value has it, and nothing else on this machine does. Dagu writes some things in lower case
LOADER = """queue: conversation-store
steps:
  - run: exec flock "$CONVERSATION_STORE_STATE/numbers.lock" sleep 300
"""


class Relay(BaseHTTPRequestHandler):
    """Stands between the workflow and ClickHouse. While `held` is set it keeps the row that withdraws a value, as a network can,
    until `let_go` is."""
    server_port = None
    held = let_go = answer = None

    def do_POST(self):
        body, cls = self.rfile.read(int(self.headers["Content-Length"])), type(self)
        is_row = cls.held is not None and "INSERT+INTO+conversations_work.suppressed" in self.path
        if is_row:
            cls.held.set()
            cls.let_go.wait(100)
        connection = HTTPConnection("127.0.0.1", cls.server_port, timeout=100)
        connection.request("POST", self.path, body, {name: value for name, value in self.headers.items() if name.startswith("X-") or name in ("User-Agent", "Content-Type")})
        response = connection.getresponse()
        answer = response.read()
        connection.close()
        with suppress(OSError):         # the client can have gone
            self.send_response(response.status)
            for name in ("Content-Type", "X-ClickHouse-Exception-Code"):
                if response.getheader(name):
                    self.send_header(name, response.getheader(name))
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
        if is_row:
            cls.answer = response.status, answer.decode()

    def log_message(self, *_):
        pass


class WholeTest(publishing.PublishingTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        folder = cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.state, cls.home, cls.dags, cls.told = folder / "state", folder / "dagu", folder / "workflows" / "dags", folder / "told"
        stand_ins, cls.sealed = folder / "stand-ins", folder / "sealed"
        for made in (cls.state, cls.home, cls.dags, stand_ins, folder / "workflows" / "bin"):
            made.mkdir(parents=True, mode=0o700)
        for script in ("conversation-withdrawal", "conversation-loader-turn", "conversation-loader-tell"):
            shutil.copy(shutil.which(script), folder / "workflows" / "bin")
        shutil.copy(ROOT / "dags" / "conversation-withdrawal.yml", cls.dags)
        (cls.dags / "conversation-loader.yml").write_text(LOADER)
        # The kaizen checkout of a loader that publishes: the real publisher, without the embedding step, which would ask the real service
        cls.publisher = folder / "kaizen"
        (cls.publisher / "conversations" / "loader").mkdir(parents=True)
        for part in ("scanner", "loader/load.py"):
            (cls.publisher / "conversations" / part).symlink_to(KAIZEN / "conversations" / part)
        config = cls.home / "config.yml"
        for name, text in {
                "dagu": f'shift_config() {{ command=$1; shift 3; exec {DAGU} "$command" --config {config} --dagu-home {cls.home} "$@"; }}; shift_config "$@"',
                "bao": f'[ ! -e {cls.sealed} ] && echo made-up', "notify-send": f'printf "%s\\n" "$@" >> {cls.told}'}.items():
            (stand_ins / name).write_text(f"#!/bin/sh\n{text}\n")
            (stand_ins / name).chmod(0o755)
        cls.environment = {
            "HOME": os.environ["HOME"], "PATH": f"{stand_ins}:{folder / 'workflows' / 'bin'}:{os.environ['PATH']}", "KAIZEN": str(KAIZEN), "BAO_ADDR": "made-up",
            "DAGU_COORDINATOR_ENABLED": "false", "CONVERSATION_STORE_STATE": str(cls.state), "CLICKHOUSE_URL": f"http://127.0.0.1:{cls.server.http_port}"}
        Relay.server_port = cls.server.http_port
        relay = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
        relay.daemon_threads = True
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        cls.addClassCleanup(relay.shutdown)
        cls.environment["CLICKHOUSE_URL"] = f"http://127.0.0.1:{relay.server_address[1]}"
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        (cls.home / "base.yml").write_text(json.dumps({"env": [{name: cls.environment[name]} for name in ("PATH", "CONVERSATION_STORE_STATE", "CLICKHOUSE_URL")]}))
        config.write_text(json.dumps({"skip_examples": True, "paths": {"dags_dir": str(cls.dags), "base_config": str(cls.home / "base.yml")},
                                      "queues": {"enabled": True}, "auth": {"mode": "none"}}))
        service = subprocess.Popen([DAGU, "start-all", "--config", config, "--dagu-home", cls.home, "--host", "127.0.0.1", "--port", str(port)],
                                   env=cls.environment, stdout=cls.enterClassContext(open(cls.home / "service.log", "w")), stderr=subprocess.STDOUT)
        cls.addClassCleanup(service.wait)
        cls.addClassCleanup(service.terminate)
        cls.printed, cls.seen_in, cls.watching = [], set(), True
        watcher = threading.Thread(target=cls.watch)
        watcher.start()
        cls.addClassCleanup(watcher.join)
        cls.addClassCleanup(setattr, cls, "watching", False)

    @classmethod
    def watch(cls):
        """Look for the word in the arguments and the environment of every process, all the time. This one has it in neither."""
        cls.looks, cls.began = 0, time.monotonic()
        while cls.watching:
            for process in Path("/proc").glob("[0-9]*"):
                for part in ("cmdline", "environ"):
                    with suppress(OSError):
                        if WORD.encode() in (process / part).read_bytes():
                            cls.seen_in.add((part, (process / "cmdline").read_bytes()[:200]))
            cls.looks += 1

    def command(self, *arguments, value=None):
        done = subprocess.run(["conversation-withdrawal", *arguments], input=value, capture_output=True, text=True, env=self.environment, timeout=100)
        self.printed.append(done.stdout + done.stderr)
        return done

    def dagu(self, *arguments):
        return subprocess.run(["dagu", arguments[0], "--config", "x", *arguments[1:]], env=self.environment, capture_output=True, text=True, timeout=60)

    def state_of(self, run, name="conversation-withdrawal"):
        with suppress(ValueError):
            return json.loads(self.dagu("status", "--format", "json", *(["--run-id", run] if run else []), name).stdout)["status"]

    def until(self, is_true, seconds=40):
        end = time.monotonic() + seconds
        while not is_true():
            self.assertLess(time.monotonic(), end, "it took too long")
            time.sleep(0.2)

    def files(self):
        """The requests that hold a value."""
        return [file.name for file in (self.state / "withdrawals").iterdir() if file.stat().st_size]

    def setUp(self):
        super().setUp()
        self.told.unlink(missing_ok=True)

    def begin(self, value):
        self.record(asked(1, "a", f"The {value} of a"), asked(2, "b", "Other"))
        self.load()
        self.assertEqual(set(self.texts()), {"a", "b"})

    def test_a_value_is_withdrawn_while_the_loader_runs(self):
        value = WORD + ' "one"\n/9$'
        self.begin(value)
        self.assertEqual(self.dagu("enqueue", self.dags / "conversation-loader.yml").returncode, 0)
        self.until(lambda: self.state_of(None, "conversation-loader") == "running")
        done = self.command(value=value + "\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("1 session is hidden until the loader's next run", done.stdout)
        self.assertIn(self.state_of(None, "conversation-loader"), ("aborted", "failed"))
        self.assertEqual((set(self.texts()), self.files()), ({"b"}, []))
        self.load()
        self.assertEqual(self.texts("a")[0], "The [redacted:suppressed] of a")
        self.assertFalse(self.told.exists())

    def test_a_run_that_fails_sends_word_and_is_finished_by_a_retry(self):
        value = WORD + " two"
        self.begin(value)
        self.sql("REVOKE ALTER DELETE ON conversations.messages FROM conversations_writer")
        self.addCleanup(self.sql, "GRANT ALTER DELETE ON conversations.* TO conversations_writer")
        done = self.command(value=value)
        request, = self.files()
        self.assertEqual(done.returncode, 1)
        self.assertIn("But the value is hidden and still on the server's disk", done.stderr)
        self.assertEqual(set(self.texts()), {"b"})
        self.until(self.told.exists)
        self.assertIn(f"conversation-withdrawal retry {request}", self.told.read_text())
        self.sql("GRANT ALTER DELETE ON conversations.* TO conversations_writer")
        done = self.command("retry", request)
        self.assertEqual((done.returncode, self.files()), (0, []), done.stderr)
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.suppressed"), "1\n")

    def test_a_row_that_arrives_after_its_run_was_stopped_is_refused(self):
        self.row_arrives_late(WORD + " four", lambda request: self.dagu("stop", "--run-id", request, self.dags / "conversation-withdrawal.yml"))

    def test_a_row_that_arrives_after_its_run_was_killed_is_refused(self):
        """With every process of the run, so that none of them closes anything on the server."""
        def kill(request):
            killed = 0
            for process in Path("/proc").glob("[0-9]*"):
                with suppress(OSError):
                    if b"conversation-withdrawal" in (process / "cmdline").read_bytes() + (process / "environ").read_bytes() and (
                            f"DAG_RUN_ID={request}".encode() in (process / "environ").read_bytes().split(b"\0")):
                        os.kill(int(process.name), signal.SIGKILL)
                        killed += 1
            self.assertGreater(killed, 2)
            self.assertTrue((self.state / "withdrawal-session").exists())
        self.row_arrives_late(WORD + " five", kill)

    def row_arrives_late(self, value, end):
        """A loader has published meanwhile, without knowing the value. If the row was taken then, the value would be on the list,
        shown, and nobody told. So it is not, and the request is still there."""
        self.begin(value)
        Relay.held, Relay.let_go, Relay.answer = threading.Event(), threading.Event(), None
        self.addCleanup(setattr, Relay, "held", None)
        self.addCleanup(Relay.let_go.set)
        launcher = subprocess.Popen(["conversation-withdrawal"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.environment)
        launcher.stdin.write(value)
        launcher.stdin.close()
        launcher.stdin = None
        self.assertTrue(Relay.held.wait(60))
        request, = self.files()
        end(request)
        self.printed.extend(launcher.communicate(timeout=60))
        self.assertEqual((launcher.returncode, self.files()), (1, [request]))
        self.assertIn(f"retry {request}", self.printed[-1])
        self.record(asked(3, "a", f"The {value} of a", "More"))
        made_up = self.dags / "conversation-loader.yml"
        made_up.write_text(re.sub(r"(?m)^schedule:.*\n", "", (ROOT / "dags" / "conversation-loader.yml").read_text()))
        self.addCleanup(made_up.write_text, LOADER)
        self.assertEqual(self.dagu("enqueue", "--run-id", loader := f"after-{request}", made_up, "--", f"KAIZEN={self.publisher}").returncode, 0)
        self.until(lambda: self.state_of(loader, "conversation-loader") in ("succeeded", "failed"), 80)
        self.assertEqual(self.state_of(loader, "conversation-loader"), "succeeded")
        self.assertIn("More", self.texts("a"))
        Relay.let_go.set()
        self.until(lambda: Relay.answer)
        Relay.held = None
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.suppressed"), "0\n")
        self.assertIn("SESSION_NOT_FOUND", Relay.answer[1])
        done = self.command("retry", request)
        self.assertEqual((done.returncode, self.files(), set(self.texts())), (0, [], {"b"}), done.stderr)

    def test_before_the_store_is_set_up_the_value_is_kept_and_can_be_discarded(self):
        self.sealed.touch()
        self.addCleanup(self.sealed.unlink)
        done = self.command(value=WORD + " three")
        request, = self.files()
        self.assertEqual(done.returncode, 1)
        self.assertIn("The value was not withdrawn: the password of conversations_writer cannot be read at kv/homelab", done.stderr)
        self.assertIn("It is not there before the conversation store is set up", done.stderr)
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.runs"), "0\n")
        self.assertEqual((self.command("discard", request).returncode, self.files()), (0, []))

    def test_a_run_that_nobody_gave_a_value_changes_nothing(self):
        """Started by hand, and by a launcher that died. The second is stopped while it waits, which sends word as well."""
        self.assertEqual(self.dagu("enqueue", self.dags / "conversation-withdrawal.yml").returncode, 0)
        self.until(self.told.exists)
        self.told.unlink()
        run = str(uuid.uuid4())
        self.assertEqual(self.dagu("enqueue", "--run-id", run, self.dags / "conversation-withdrawal.yml").returncode, 0)
        self.until(lambda: self.state_of(run) == "running")
        self.dagu("stop", "--run-id", run, self.dags / "conversation-withdrawal.yml")
        self.until(self.told.exists)
        self.assertIn(f"Run {run} of conversation-withdrawal did not finish", self.told.read_text())
        self.assertIn("It holds no value. Give the value again", self.told.read_text())
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.runs"), "0\n")

    @classmethod
    def tearDownClass(cls):
        """What all of them left behind."""
        check, folder = cls(), cls.folder
        files = [path for root in (cls.home, cls.state, cls.told) for path in ([root] if root.is_file() else root.rglob("*")) if path.is_file()]
        holding = [str(path) for path in files if WORD.encode() in path.read_bytes() or WORD in str(path)]
        check.assertEqual(holding, [], f"files below {folder} hold a value")
        check.assertEqual([path.suffix for path in files if path.suffix in (".gz", ".zst", ".db")], [], "files that this check cannot read")
        history = [path for path in files if "dag-runs" in path.parts and path.stat().st_size]
        check.assertTrue(any(b"conversation-loader-turn withdrawal" in path.read_bytes() for path in history), "Dagu's history is not where this looks")
        check.assertNotIn(WORD, "".join(cls.printed))
        check.assertEqual(cls.seen_in, set())
        check.assertGreater(cls.looks / (time.monotonic() - cls.began), 5, "too few looks a second at the processes")
        check.assertNotIn(WORD, cls.server.log_path.read_text(errors="replace"))
        super().tearDownClass()

    def runTest(self):
        """Lets `tearDownClass` have the assertions."""


if __name__ == "__main__":
    unittest.main()
