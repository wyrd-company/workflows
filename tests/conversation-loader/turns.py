"""How the loader, a collection and a withdrawal take turns, on a local ClickHouse.

    KAIZEN=<a kaizen checkout with the loader> CLICKHOUSE_BINARY=<ClickHouse 26.8.37.168> python3 turns.py [class or test]

conversation-loader-turn runs as it is, but for its waits, which are shorter. What it starts is either the kaizen
repository's loader or MADE_UP, which is that loader with other work in place of its first stage, so that a test decides
what is under way on the server. `bao` is a stand-in, and every address is the local server's.
"""
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
KAIZEN = Path(os.environ["KAIZEN"]).resolve()
sys.path.insert(0, str(KAIZEN / "conversations" / "tests"))
from local_clickhouse import conversation_store, local_clickhouse  # noqa: E402
from made_up import XOLOTL_SQL, exchange, in_parts, said  # noqa: E402

SHORTER = {"TICK": 0.1, "GRACE": 2, "WIND_UP": 2, "LOADER_LEAVES": 7, "SERVER_IS_DONE": 8, "OTHER_COLLECTION": 3, "RUN_ENDS": 100}
MADE_UP = '''
import os, signal, sys, time
sys.path.insert(0, {loader!r})
import load

def work(db):
    """What $WORK says, as Python, where `db` is the loader's connection."""
    exec(os.environ["WORK"])
    yield load.Counter(read=1)
if __name__ == "__main__":      # and not in the scanner's processes
    load.reduce.reduce_due = work
    load.main()
'''
# A collection that says what it found when it began, and whether anything of the loader came while it worked.
COLLECTION = '''
import json, sys, time
from http.client import HTTPConnection
port, answer, seconds = int(sys.argv[1]), sys.argv[2], float(sys.argv[3])
def running():
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/", "SELECT count() FROM system.processes WHERE http_user_agent = 'conversation-loader'", {{"User-Agent": "collection"}})
    return int(connection.getresponse().read())
began, most = time.time(), 0
while True:
    most = max(most, running())
    if time.time() - began >= seconds:
        break
    time.sleep(0.02)
json.dump({{"began": began, "ended": time.time(), "loader statements": most}}, open(answer, "w"))
print("collected")
'''


# A withdrawal that does what $WORK says, with a connection to the server that $CLICKHOUSE_SESSION and the others name.
WITHDRAWAL = f'''
import os, sys, time
sys.path.insert(0, {str(KAIZEN / "conversations" / "loader")!r})
import clickhouse as ch
db = ch.from_environment()
exec(os.environ["WORK"])
'''


class Relay:
    """Stands between a turn and the server, and holds the requests that contain `marker`: before the server has them, as when
    they are on their way, or the answers to them. It has a request whole before it passes it on, so the server gets it also
    when the one who sent it is gone."""

    def __init__(self, port, marker, answers=False):
        self.port, self.marker, self.answers = port, marker, answers
        self.came, self.go, self.status = threading.Event(), threading.Event(), None
        self.door = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.door.getsockname()[1]}"
        threading.Thread(target=self.listen, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.go.set()
        self.door.close()

    def listen(self):
        with suppress(OSError):
            while True:
                threading.Thread(target=self.pass_on, args=(self.door.accept()[0],), daemon=True).start()

    def pass_on(self, client):
        with client, client.makefile("rb") as given:
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                head += given.readline()
            request = head + given.read(int(re.search(rb"(?i)content-length: (\d+)", head)[1]))
            held = self.marker in request
            if held and not self.answers:
                self.came.set()
                self.go.wait()
            with socket.create_connection(("127.0.0.1", self.port)) as server:
                server.sendall(request)
                answer = b"".join(iter(lambda: server.recv(65536), b""))
            if held and self.answers:
                self.came.set()
                self.go.wait()
            if held:
                self.status = int(answer.split()[1]), b"SESSION_NOT_FOUND" in answer
            with suppress(OSError):         # the client can be gone
                client.sendall(answer)


class Turns(unittest.TestCase):
    """One server for a class. Each test has a state folder of its own."""
    store = staticmethod(conversation_store)
    waits, changes = {}, {}         # other waits than SHORTER, and other changes of the script

    @classmethod
    def setUpClass(cls):
        cls.server = cls.enterClassContext(cls.store())
        cls.shared = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="turns-")))
        script = (ROOT / "bin" / "conversation-loader-turn").read_text()
        for name, seconds in {**SHORTER, **cls.waits}.items():
            script, count = re.subn(rf"(?m)^{name} = [\d._]+ ", f"{name} = {seconds} ", script)
            assert count == 1, name
        for old, new in cls.changes.items():
            assert script.count(old) == 1, old
            script = script.replace(old, new)
        cls.write(cls.shared / "bin" / "conversation-loader-turn", script)
        # What it runs, by name: the passwords are made up.
        cls.write(cls.shared / "bin" / "bao", """#!/bin/sh
echo "$*" >> "$CONVERSATION_STORE_STATE/../bao.log"
if [ "$3" = "-field=api_key" ]; then
    [ -z "$NO_EMBED_KEY" ] && printf '%s\n' made-up-gateway-key
else
    [ -z "$NO_PASSWORD" ] && printf '%s\n' made-up
fi
""")
        cls.made_up = cls.shared / "kaizen"
        cls.write(cls.made_up / "conversations" / "loader" / "load.py", MADE_UP.format(loader=str(KAIZEN / "conversations" / "loader")))
        (cls.made_up / "conversations" / "scanner").symlink_to(KAIZEN / "conversations" / "scanner")
        cls.write(cls.shared / "collection.py", COLLECTION.format())
        cls.write(cls.shared / "withdrawal.py", WITHDRAWAL)

    @classmethod
    def real_publishing(cls):
        """Run the actual publisher in the test checkout before any embedding step is installed there."""
        script = cls.made_up / "conversations/loader/load.py"
        script.unlink()
        cls.write(script, f"""import os, sys
sys.path.insert(0, {str(KAIZEN / 'conversations/loader')!r})
from load import main
if __name__ == "__main__":
    assert "EMBED_API_KEY" not in os.environ
    main()
""")

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="turn-", ignore_cleanup_errors=True)))
        self.state = self.folder / "state"
        self.last_run = self.state / "last-run.json"
        # The server is shared by the tests of a class. This comes after every process of the test has been ended.
        self.addCleanup(self.sql, "KILL QUERY WHERE http_user_agent = 'conversation-loader' SYNC")

    # ---- What the tests start

    def start(self, *turn, **environment):
        """Start conversation-loader-turn, in a group of its own as a workflow does. Nothing of it outlives the test."""
        process = subprocess.Popen(["conversation-loader-turn", *map(str, turn)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, process_group=0, cwd="/", env={
            "PATH": f"{self.shared / 'bin'}:{os.environ['PATH']}", "HOME": os.environ["HOME"], "CONVERSATION_STORE_STATE": str(self.state),
            "CLICKHOUSE_URL": f"http://127.0.0.1:{self.server.http_port}", "DAG_RUN_ID": "made-up-run", "KAIZEN": str(self.made_up), **environment})

        def end():
            """All that was started, before the pipes are read to their end: whoever is left could keep them open."""
            for number in (signal.SIGCONT, signal.SIGKILL):
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, number)
            self.end_steps()
            with suppress(subprocess.TimeoutExpired):
                process.communicate(timeout=10)
        self.addCleanup(end)
        return process

    def loader(self, work="pass", **environment):
        return self.start("loader", WORK=textwrap.dedent(work), **environment)

    def withdrawal(self, work="pass", **environment):
        return self.start("withdrawal", sys.executable, self.shared / "withdrawal.py", WORK=textwrap.dedent(work), **environment)

    def end_steps(self):
        for process in self.steps():
            with suppress(ProcessLookupError):
                os.kill(process, signal.SIGKILL)

    def steps(self):
        """The processes of the loader that conversation-loader-turn started."""
        found = subprocess.run(["pgrep", "-f", f"{self.shared}/kaizen/conversations/loader/(load|embed).py|{KAIZEN}/conversations/loader/load.py"], capture_output=True, text=True).stdout
        def of_this_test(process):
            try:
                return f"CONVERSATION_STORE_STATE={self.state}".encode() in Path(f"/proc/{process}/environ").read_bytes().split(b"\0")
            except OSError:
                return False
        return [int(process) for process in found.split() if of_this_test(process)]

    def collection(self, seconds=0.3):
        self.answer = self.folder / f"collected-{time.monotonic_ns()}.json"
        process = self.start("collection", sys.executable, self.shared / "collection.py", self.server.http_port, self.answer, seconds)
        process.answer = self.answer
        return process

    def ended(self, process, timeout=40):
        """Its status and what it said, once it has ended."""
        process.printed, process.said = process.communicate(timeout=timeout)
        return process.returncode, process.said.replace("conversation-loader-turn: ", "").strip()

    def collected(self, process, *said):
        """The collection did its work with nothing of the loader beside it. Gives when it began."""
        code, told = self.ended(process)
        self.assertEqual((code, process.printed, told.splitlines()), (0, "collected\n", list(said)))
        answer = json.loads(process.answer.read_text())
        self.assertEqual(answer["loader statements"], 0)
        return answer["began"]

    def killed(self, work):
        """The session of a loader that was killed with all its processes, while a statement of it ran."""
        loader = self.loader(work)
        self.until(self.at_work)
        for process in [loader.pid, *self.steps()]:
            os.kill(process, signal.SIGKILL)
        loader.wait()
        return self.session()

    # ---- What the server and the files hold

    def sql(self, statement):
        return self.server.query(statement)

    def until(self, what, seconds=20):
        until = time.monotonic() + seconds
        while not (found := what()):
            self.assertLess(time.monotonic(), until, "it did not come")
            time.sleep(0.02)
        return found

    def statement_runs(self):
        return int(self.sql("SELECT count() FROM system.processes WHERE http_user_agent = 'conversation-loader' AND startsWith(query, 'SELECT sleep')"))

    def at_work(self):
        """Whether the loader of this test has a statement under way."""
        return self.session() and self.statement_runs()

    def is_free(self, lock):
        """Whether nobody has this lock."""
        return subprocess.run(["flock", "--nonblock", self.state / f"{lock}.lock", "true"]).returncode == 0

    def session(self, of="loader-session"):
        try:
            return (self.state / of).read_text()
        except FileNotFoundError:
            return None

    def is_refused(self, session):
        """Whether the server refuses a statement of the loader that arrives only now."""
        done = subprocess.run(["curl", "-s", "--get", "-H", "X-ClickHouse-User: conversations_writer", "--data-urlencode", f"session_id={session}", "--data-urlencode", "session_check=1",
                               "--data-urlencode", "query=SELECT 1", f"http://127.0.0.1:{self.server.http_port}/"], capture_output=True, text=True).stdout
        return "SESSION_NOT_FOUND" in done

    def last(self):
        return json.loads(self.last_run.read_text())

    def asked_for_the_password(self):
        log = self.folder / "bao.log"
        return log.read_text().splitlines() if log.exists() else []


SLOW = 'db.execute("SELECT sleep(3)")'


class CollectionAndLoader(Turns):
    def test_a_loader_that_starts_during_a_collection_does_nothing(self):
        collection = self.collection(3)
        self.until((self.state / "work.lock").exists)
        time.sleep(0.5)
        before = self.sql("SELECT count() FROM conversations_work.runs")
        self.assertEqual(self.ended(self.loader()), (0, "nothing done: a collection or another run has its turn"))
        self.assertIsNone(collection.poll())
        self.collected(collection)
        self.assertEqual((self.asked_for_the_password(), self.last_run.exists()), ([], False))
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.runs"), before)

    def test_a_collection_that_starts_during_a_statement_of_the_loader_waits_for_its_end(self):
        loader = self.loader(SLOW + "; " + SLOW)
        self.until(self.at_work)
        session, began = self.session(), time.time()
        self.assertGreater(self.collected(self.collection()) - began, 1.5)
        code, said = self.ended(loader)
        self.assertEqual((code, said.splitlines()[-1]), (0, "stopped: a collection has its turn"))
        self.assertTrue(self.is_refused(session))
        self.assertIsNone(self.session())
        self.assertEqual((self.last()["outcome"], self.last()["steps"]["loader"]["finished"], self.last()["last finished"]), ("stopped", False, None))

    def test_a_collection_does_not_wait_for_a_loader_between_statements(self):
        """As while it scans texts, or waits for embeddings."""
        ready = self.folder / "ready"
        loader = self.loader(f'db.execute("SELECT 1"); open({str(ready)!r}, "w").close(); time.sleep(30)')
        self.until(ready.exists)
        began = time.time()
        self.assertLess(self.collected(self.collection()) - began, 3)
        self.assertEqual((self.ended(loader)[0], self.last()["outcome"], self.last()["why"]), (0, "stopped", "a collection has its turn"))

    def test_the_loader_runs_again_after_a_collection(self):
        self.collected(self.collection())
        self.assertEqual(self.ended(self.loader())[0], 0)
        self.assertEqual(self.last()["outcome"], "finished")


class Together(Turns):
    def test_neither_begins_beside_the_other(self):
        """The loader sends one short statement after the other, and notes when each began and ended. A collection comes at the same
        moment several times, and then ever later among the statements. None of them was under way beside a collection."""
        statements, collected, met = self.folder / "statements", [], []
        statements.touch()

        def sent():
            return len(statements.read_text().splitlines())
        work = f"""
            with open({str(statements)!r}, "a") as log:
                while True:
                    began = time.time()
                    db.execute("SELECT 1")
                    print(began, time.time(), file=log, flush=True)"""
        for later in (0, 0, 0, 0, 1, 10, 50, 51, 52, 53):
            gate, started, before = threading.Barrier(2), {}, sent()

            def go(name, start, ready=lambda: True):
                gate.wait()
                self.until(ready)
                started[name] = start()
            threads = [threading.Thread(target=go, args=one) for one in (("loader", lambda: self.loader(work)), ("collection", lambda: self.collection(0.3), lambda: sent() >= before + later))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.collected(started["collection"])
            answer = json.loads(started["collection"].answer.read_text())
            collected.append((answer["began"], answer["ended"]))
            code, said = self.ended(started["loader"])
            self.assertEqual(code, 0, said)
            met.append(said.splitlines()[-1].partition(":")[0])
        self.assertLessEqual(set(met), {"nothing done", "stopped"})
        self.assertEqual(met[-6:], ["stopped"] * 6)
        times = [tuple(map(float, line.split())) for line in statements.read_text().splitlines()]
        self.assertGreater(len(times), 200)
        self.assertEqual([one for one in times if any(one[0] < ended and began < one[1] for began, ended in collected)], [])


class LoaderThatStays(Turns):
    """A loader that does not stop when it is asked."""
    IGNORES = "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True: db.execute('SELECT sleep(0.3)')"

    def test_it_is_killed(self):
        loader = self.loader(self.IGNORES)
        self.until(self.at_work)
        session, processes = self.session(), self.steps()
        self.assertTrue(processes)
        self.collected(self.collection())
        self.assertEqual(self.ended(loader)[1].splitlines()[-1], "stopped: a collection has its turn")
        self.assertEqual((self.last()["steps"]["loader"]["ended"], self.steps()), ("it ended with status -9 and no report", []))
        self.assertTrue(self.is_refused(session))

    def test_so_is_one_that_nobody_watches(self):
        """What conversation-loader-turn started goes on when it is gone itself, and keeps the locks: no other loader begins, and a
        collection ends it."""
        loader = self.loader(self.IGNORES)
        self.until(self.at_work)
        loader.kill()
        loader.wait()
        self.assertTrue(self.steps())
        self.assertEqual(self.ended(self.start("loader")), (0, "nothing done: a collection or another run has its turn"))
        self.collected(self.collection(), "the lock is still held after 7 seconds, so a loader run that has it is killed")
        self.assertEqual((self.steps(), self.session()), ([], None))

    def test_so_is_one_that_hangs_as_a_whole(self):
        loader = self.loader(self.IGNORES)
        self.until(self.at_work)
        os.kill(loader.pid, signal.SIGSTOP)
        self.collected(self.collection(), "the lock is still held after 7 seconds, so a loader run that has it is killed")
        self.assertEqual((self.ended(loader)[0], self.steps()), (-signal.SIGKILL, []))


class LoaderThatCannotBeEnded(Turns):
    """As one that hangs in the kernel. Here the script sends no SIGKILL, and the loader ignores SIGTERM. It sends no statement
    either, as the server would refuse that once the session is closed."""
    changes = {"for number in (signal.SIGTERM, signal.SIGKILL):": "for number in (signal.SIGTERM,):"}

    def test_the_run_fails_and_no_other_begins(self):
        hangs = self.folder / "hangs"
        loader = self.loader(f"signal.signal(signal.SIGTERM, signal.SIG_IGN); open({str(hangs)!r}, 'w').close(); time.sleep(120)")
        self.until(hangs.exists)
        loader.terminate()
        code, said = self.ended(loader, 20)
        why = "the loader was killed and has not ended. No other run starts beside it"
        self.assertEqual((code, said.splitlines()[-1], self.last()["outcome"], self.last()["why"]), (1, f"failed: {why}", "failed", why))
        self.assertTrue(self.steps())
        self.assertEqual(self.ended(self.loader()), (0, "nothing done: a collection or another run has its turn"))


class TimeLimit(Turns):
    waits = {"RUN_ENDS": 4}
    # Drive only the run deadline. Startup, signal delivery and session cleanup use their real clocks.
    deadline = '            raise Failed(f"the run did not end within {RUN_ENDS // 3600} hours, so it was stopped")'
    changes = {
        '    intent, asked, until = lock("collection"), [], time.monotonic() + RUN_ENDS':
        '    intent, asked, until = lock("collection"), [], RUN_ENDS',
        '        if time.monotonic() >= until:\n' + deadline:
        '        elapsed = int((STATE.parent / "elapsed").read_text())\n'
        '        if elapsed >= until:\n' + deadline + '\n'
        '        (STATE.parent / "checked").write_text(str(elapsed))',
    }

    def test_a_run_ends_at_its_limit_and_leaves_nothing(self):
        elapsed, checked = self.folder / "elapsed", self.folder / "checked"

        def advance(seconds):
            pending = elapsed.with_suffix(".new")
            pending.write_text(str(seconds))
            pending.replace(elapsed)

        advance(0)
        loader = self.loader("while True: db.execute('SELECT sleep(0.3)')")
        # The real publisher starts four low-priority scanner processes before it reaches the query.
        self.until(lambda: self.at_work() or loader.poll() is not None, seconds=60)
        if loader.poll() is not None:
            self.fail(f"loader ended before the deadline test became active: {self.ended(loader)}")
        session = self.session()

        advance(self.waits["RUN_ENDS"] - 1)
        self.until(lambda: checked.read_text() == str(self.waits["RUN_ENDS"] - 1))
        self.assertIsNone(loader.poll())

        advance(self.waits["RUN_ENDS"])
        code, said = self.ended(loader)
        self.assertEqual((code, said.splitlines()[-1]), (1, "failed: the run did not end within 0 hours, so it was stopped"))
        last = self.last()
        step = last["steps"]["loader"]
        self.assertEqual((last["outcome"], step["finished"], step["run"]), ("failed", False, 1))
        self.assertNotIn("fault", step)
        self.assertEqual((self.steps(), self.session(), self.statement_runs()), ([], None, 0))
        self.assertTrue(self.is_refused(session))
        self.assertTrue(self.is_free("work"))
        self.assertTrue(self.is_free("numbers"))


class LeftOnTheServer(Turns):
    """What a loader that was killed left behind."""

    def test_the_next_turn_waits_for_the_statement(self):
        for turn in ("collection", "loader"):
            with self.subTest(turn=turn):
                session, began = self.killed(SLOW), time.time()
                if turn == "collection":
                    self.assertGreater(self.collected(self.collection()) - began, 1.5)
                else:
                    self.assertEqual(self.ended(self.loader())[0], 0)
                    self.assertGreater(time.time() - began, 1.5)
                self.assertTrue(self.is_refused(session))
                self.assertIsNone(self.session())

    def test_a_collection_goes_ahead_when_it_cannot_ask_the_server(self):
        self.killed(SLOW)
        for environment, why in (({"NO_PASSWORD": "1"}, "the password of conversations_writer cannot be read"), ({"CLICKHOUSE_URL": "http://127.0.0.1:1"}, "after 8 seconds, ClickHouse cannot be reached: ConnectionRefusedError")):
            with self.subTest(why=why):
                code, said = self.ended(collection := self.start("collection", "echo", "collected", **environment))
                self.assertEqual((code, collection.printed), (0, "collected\n"))
                self.assertIn(why, said)
                self.assertTrue(self.session())

    def test_a_session_that_is_gone_is_no_hindrance(self):
        """After the server was restarted, and after a run that was killed before it opened its session."""
        self.state.mkdir()
        (self.state / "loader-session").write_text("made-up")
        self.collected(self.collection())
        self.assertIsNone(self.session())

    def test_a_statement_outlives_its_session(self):
        """The view of the store tells of it, also when the server has no such session any more."""
        self.state.mkdir()
        (self.state / "loader-session").write_text("made-up")
        running = subprocess.Popen(["curl", "-s", "-A", "conversation-loader", "-H", "X-ClickHouse-User: conversations_writer", "--data", "SELECT sleep(3)",
                                    f"http://127.0.0.1:{self.server.http_port}/"], stdout=subprocess.DEVNULL)
        self.addCleanup(running.wait)
        self.until(self.at_work)
        began = time.time()
        self.assertGreater(self.collected(self.collection()) - began, 1.5)

    def test_nothing_is_asked_when_no_loader_was_there(self):
        self.collected(self.collection())
        self.assertEqual(self.asked_for_the_password(), [])


class NeverDone(Turns):
    """A statement that outlasts what is waited for."""

    def setUp(self):
        super().setUp()
        self.killed('db.execute("SELECT sleepEachRow(1) FROM numbers(60) SETTINGS max_block_size = 1")')
        self.addCleanup(self.sql, "KILL QUERY WHERE http_user_agent = 'conversation-loader' SYNC")

    def test_neither_a_withdrawal_nor_a_loader_begins(self):
        """They take no number while the last run can still write, and say why."""
        why = "after 8 seconds, it is not certain that no statement runs any more in the loader-session"
        runs = self.sql("SELECT count() FROM conversations_work.runs")
        marker = self.folder / "marker"
        self.assertEqual(self.ended(self.start("withdrawal", "touch", marker)), (1, f"{why}. The withdrawal has not begun, and nothing was written"))
        code, said = self.ended(self.loader())
        self.assertEqual((code, said.splitlines()[-1], self.last()["steps"]), (1, f"failed: {why}", {}))
        self.assertEqual((marker.exists(), self.sql("SELECT count() FROM conversations_work.runs")), (False, runs))
        self.assertTrue(self.session())

    def test_a_collection_waits_for_a_statement_no_longer_than_its_limit(self):
        code, said = self.ended(collection := self.collection())
        self.assertEqual((code, collection.printed), (0, "collected\n"))
        self.assertEqual(said, "the collection goes ahead, though the loader's last run may have left work on the server: "
                         "after 8 seconds, it is not certain that no statement runs any more in the loader-session")
        self.assertTrue(self.session())         # so the next turn looks again


class OnItsWay(Turns):
    """A write of a run that was killed, which the server gets only once the next run is at work. Both kinds write a run number."""

    def test_it_is_refused_whoever_comes_next(self):
        for first in ("loader", "withdrawal"):
            for second in ("loader", "withdrawal"):
                with self.subTest(first=first, second=second), Relay(self.server.http_port, b"INSERT+INTO+conversations_work.runs") as relay:
                    work = "" if first == "loader" else 'db.insert("conversations_work.runs", ("number",), [ch.uint64(990_000)])'
                    held = getattr(self, first)(work, CLICKHOUSE_URL=relay.url, CLICKHOUSE_USER="conversations_writer")
                    self.until(relay.came.is_set)
                    os.killpg(held.pid, signal.SIGKILL)
                    self.end_steps()
                    held.wait()
                    at_work = self.folder / f"at-work-{first}-{second}"
                    following = getattr(self, second)(f"open({str(at_work)!r}, 'w').close(); time.sleep(3)", CLICKHOUSE_USER="conversations_writer")
                    self.until(at_work.exists)
                    before = self.sql("SELECT count() FROM conversations_work.runs")
                    relay.go.set()
                    self.until(lambda: relay.status)
                    self.assertEqual((relay.status, self.sql("SELECT count() FROM conversations_work.runs")), ((500, True), before))
                    self.assertEqual(self.ended(following)[0], 0)


class SlowAnswers(Turns):
    def test_a_collection_goes_ahead_when_its_time_is_over_and_says_so(self):
        """The server would answer after 30 seconds, where 8 are left for all of its answers."""
        self.killed(SLOW)
        with Relay(self.server.http_port, b"close_session=1", answers=True) as relay:
            timer = threading.Timer(30, relay.go.set)
            timer.start()
            self.addCleanup(timer.cancel)
            began = time.time()
            collection = self.start("collection", "date", "+%s.%N", CLICKHOUSE_URL=relay.url)
            code, said = self.ended(collection)
        self.assertLess(float(collection.printed) - began, 20)       # with much room for a busy machine
        self.assertEqual((code, said), (0, "the collection goes ahead, though the loader's last run may have left work on the server: after 8 seconds, it is not certain that no statement runs any more in the loader-session"))


class Deletes(Turns):
    def setUp(self):
        super().setUp()
        self.sql("TRUNCATE TABLE conversations_work.records")
        self.sql("INSERT INTO conversations_work.records (id, session) VALUES ('a', 'made up'), ('b', 'made up')")
        self.state.mkdir()
        (self.state / "loader-session").write_text("made-up")      # as a run that was killed leaves it
        self.addCleanup(self.sql, "KILL MUTATION WHERE database = 'conversations_work' SYNC")

    def fail_a_delete(self):
        self.sql("ALTER TABLE conversations_work.records DELETE WHERE throwIf(id = 'a', 'a message that quotes a row')")
        self.until(lambda: self.sql("SELECT length(failing_mutations) FROM conversations.loader_activity") != "0")

    def test_a_collection_waits_for_one_that_runs(self):
        self.sql("ALTER TABLE conversations_work.records DELETE WHERE id = 'a' AND sleepEachRow(1.5) = 0")
        began = time.time()
        self.assertGreater(self.collected(self.collection()) - began, 1)
        self.assertEqual(self.sql("SELECT unfinished_mutations FROM conversations.loader_activity"), "0")

    def test_a_collection_goes_past_one_that_failed_and_the_loader_does_not_run(self):
        self.fail_a_delete()
        failed = "conversations_work.records (FUNCTION_THROW_IF_VALUE_IS_NON_ZERO)"
        self.collected(self.collection(), f"goes ahead past deletes that failed, in {failed}")
        self.assertIsNone(self.session())
        runs = self.sql("SELECT count() FROM conversations_work.runs")
        code, said = self.ended(self.loader())
        why = f"a delete in the conversation store keeps failing, in {failed}. The loader waits until a person has seen to it"
        self.assertEqual((code, said.splitlines()[-1], self.last()["why"], self.session()), (1, f"failed: {why}", why, None))
        self.assertEqual(self.sql("SELECT count() FROM conversations_work.runs"), runs)

    def test_a_collection_waits_for_one_that_runs_beside_one_that_failed(self):
        self.fail_a_delete()
        self.sql("SYSTEM STOP MERGES conversations_work.items")
        self.addCleanup(self.sql, "SYSTEM START MERGES conversations_work.items")
        self.sql("INSERT INTO conversations_work.items (item_hash) VALUES ('a')")
        self.sql("ALTER TABLE conversations_work.items DELETE WHERE item_hash = 'a'")
        code, said = self.ended(collection := self.collection())
        self.assertEqual((code, collection.printed), (0, "collected\n"))        # and no longer than its limit
        self.assertEqual(said, "the collection goes ahead, though the loader's last run may have left work on the server: after 8 seconds, it is not certain that no delete in the conversation store is left")


class StopsWhileItLooksAway(Turns):
    """What asks the loader to stop reaches the loader itself as well as conversation-loader-turn, which looks for it now and then.
    Here that is every two seconds, so the loader has mostly ended by then."""
    waits = {"TICK": 2}
    ENDS = {"with its report": "", "before it can print one": "signal.signal(signal.SIGTERM, signal.SIG_DFL)",
            "with a fault of its own": "signal.signal(signal.SIGTERM, lambda *_: {}['made up'])"}

    def stop(self, end, other):
        """A loader that is asked to stop while it sends no statement, as while it scans texts."""
        ready = self.folder / f"ready-{time.monotonic_ns()}"
        loader = self.loader(f"{self.ENDS[end]}\ndb.execute('SELECT 1')\nopen({str(ready)!r}, 'w').close()\ntime.sleep(60)")
        self.until(ready.exists)
        self.assertEqual(self.ended(other())[0], 0)
        return self.ended(loader)[0], self.last()["outcome"], self.last()["why"]

    def test_a_loader_that_stops_for_another_is_no_failure(self):
        withdrawal = "withdrawal", lambda: self.start("withdrawal", "true"), "it was asked to stop"
        for end in ("with its report", "before it can print one"):
            for name, other, why in (withdrawal, ("collection", self.collection, "a collection has its turn")):
                with self.subTest(end=end, other=name):
                    self.assertEqual(self.stop(end, other), (0, "stopped", why))

    def test_one_that_fails_just_then_is_told(self):
        for name, other in (("withdrawal", lambda: self.start("withdrawal", "true")), ("collection", self.collection)):
            with self.subTest(other=name):
                self.assertEqual(self.stop("with a fault of its own", other), (1, "failed", "the loader did not finish: KeyError"))

    def test_one_that_ends_without_a_report_is_told(self):
        for work, why in (("os._exit(3)", "it ended with status 3 and no report"), ("os.kill(os.getpid(), signal.SIGTERM)", "something stopped it")):
            with self.subTest(work=work):
                self.assertEqual((self.ended(self.loader(work))[0], self.last()["why"]), (1, f"the loader did not finish: {why}"))


class Withdrawals(Turns):
    def test_it_ends_a_loader_and_has_the_run_numbers_to_itself(self):
        loader = self.loader(SLOW)
        self.until(self.at_work)
        marker = self.folder / "marker"
        withdrawal = self.start("withdrawal", "sh", "-c", f"echo began > {marker}; sleep 2; echo withdrawn; exit 3")
        self.until(marker.exists)
        self.assertEqual(self.ended(loader)[1].splitlines()[-1], "stopped: it was asked to stop")
        self.assertEqual(self.steps(), [])
        self.assertEqual(self.ended(self.loader()), (0, "nothing done: a withdrawal is under way"))
        self.assertEqual((self.ended(withdrawal), withdrawal.printed), ((3, ""), "withdrawn\n"))
        self.assertEqual(self.ended(self.loader())[0], 0)

    def test_it_kills_a_loader_that_stays(self):
        loader = self.loader(LoaderThatStays.IGNORES)
        self.until(self.at_work)
        os.kill(loader.pid, signal.SIGSTOP)
        withdrawal = self.start("withdrawal", "echo", "withdrawn")
        self.assertEqual((self.ended(withdrawal), withdrawal.printed), ((0, "the lock is still held after 7 seconds, so a loader run that has it is killed"), "withdrawn\n"))
        self.assertEqual(self.steps(), [])

    def test_it_does_not_begin_without_the_lock(self):
        """Another withdrawal holds it, which nobody kills."""
        marker = self.folder / "marker"
        other = self.start("withdrawal", "sh", "-c", f"echo began > {marker}; sleep 30")
        self.until(marker.exists)
        withdrawal = self.start("withdrawal", "echo", "withdrawn")
        code, said = self.ended(withdrawal)
        self.assertEqual((code, withdrawal.printed, other.poll()), (1, "", None))
        self.assertIn("The withdrawal has not begun, and nothing was written", said)

    def test_it_does_not_wait_for_a_collection(self):
        collection = self.collection(6)
        self.until(lambda: (self.state / "work.lock").exists())
        withdrawal = self.start("withdrawal", "echo", "withdrawn")
        self.assertEqual(self.ended(withdrawal, 5), (0, ""))
        self.assertIsNone(collection.poll())
        self.collected(collection)


class SessionsOfWithdrawals(Turns):
    """What a withdrawal sends may arrive when it is gone. No later run may take a number while that can still take effect."""
    RECORDED = "withdrawal-session"

    def begun(self, command="sleep 30"):
        """A withdrawal that is under way, with its session."""
        marker = self.folder / f"marker-{time.monotonic_ns()}"
        process = self.start("withdrawal", "sh", "-c", f"echo began > {marker}; {command}")
        self.until(marker.exists)
        return process, self.session(self.RECORDED)

    def kill(self, process):
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()

    def test_its_command_has_the_session_which_is_closed_when_it_ends(self):
        for status in (0, 3):
            with self.subTest(status=status):
                withdrawal, session = self.begun(f'echo "$CLICKHOUSE_URL $CLICKHOUSE_USER $CLICKHOUSE_PASSWORD $CLICKHOUSE_SESSION"; sleep 1; exit {status}')
                self.assertFalse(self.is_refused(session))
                self.assertEqual(self.ended(withdrawal), (status, ""))
                self.assertEqual(withdrawal.printed, f"http://127.0.0.1:{self.server.http_port} conversations_writer made-up {session}\n")
                self.assertEqual((self.session(self.RECORDED), self.is_refused(session)), (None, True))

    def test_the_next_run_closes_the_session_of_one_that_was_killed(self):
        for name, next_run in (("loader", self.loader), ("withdrawal", lambda: self.start("withdrawal", "true"))):
            with self.subTest(next=name):
                withdrawal, session = self.begun()
                self.kill(withdrawal)
                self.assertEqual((self.session(self.RECORDED), self.is_refused(session)), (session, False))
                self.assertEqual(self.ended(next_run())[0], 0)
                self.assertEqual((self.session(self.RECORDED), self.is_refused(session)), (None, True))

    def test_it_keeps_the_run_numbers_until_its_session_is_closed(self):
        """The next withdrawal records its own session in the same place."""
        slow = 'curl -s "$CLICKHOUSE_URL/?session_id=$CLICKHOUSE_SESSION&session_check=1" -H "X-ClickHouse-User: $CLICKHOUSE_USER" -d "SELECT sleep(1.5)" > /dev/null 2>&1 &'
        withdrawal = self.start("withdrawal", "sh", "-c", f"{slow} sleep 0.5; echo done")
        self.assertEqual(withdrawal.stdout.readline(), "done\n")
        time.sleep(0.3)
        self.assertEqual((self.is_free("numbers"), self.session(self.RECORDED) is None), (False, False))
        self.assertEqual(self.ended(withdrawal), (0, ""))
        self.assertEqual((self.is_free("numbers"), self.session(self.RECORDED)), (True, None))

    def test_the_next_run_waits_for_a_statement_that_the_server_has_begun(self):
        slow = f'curl -s "$CLICKHOUSE_URL/?session_id=$CLICKHOUSE_SESSION&session_check=1" -H "X-ClickHouse-User: $CLICKHOUSE_USER" -A made-up-slow -d "SELECT sleep(3)"'
        def runs():
            return int(self.sql("SELECT count() FROM system.processes WHERE http_user_agent = 'made-up-slow'"))
        for next_run in (lambda: self.loader("open(os.environ['MARKER'], 'w').close()", MARKER=str(self.folder / "came")), lambda: self.start("withdrawal", "touch", self.folder / "came")):
            (self.folder / "came").unlink(missing_ok=True)
            withdrawal, _ = self.begun(slow)
            self.until(runs)
            self.kill(withdrawal)
            following = next_run()
            time.sleep(0.5)
            self.assertEqual((runs(), (self.folder / "came").exists()), (1, False))
            self.until((self.folder / "came").exists)
            self.assertEqual(runs(), 0)
            self.assertEqual(self.ended(following)[0], 0)

    def test_a_collection_leaves_it_alone(self):
        """It closes the session of a loader that was killed, and the withdrawal beside it goes on."""
        loaders = self.killed(SLOW)
        withdrawal, session = self.begun()
        self.collected(self.collection())
        self.assertEqual((self.session(), self.is_refused(loaders)), (None, True))
        self.assertEqual((self.session(self.RECORDED), self.is_refused(session)), (session, False))
        self.assertIsNone(withdrawal.poll())


class TheCommand(Turns):
    """A collection and a withdrawal end as their command does."""

    def test_its_output_and_its_status_are_passed_on(self):
        done = self.start("collection", "sh", "-c", 'echo out; echo err >&2; echo "$DAY" "$0" "$1"; exit 7', "a b", "*", DAY="2026-01-02")
        self.assertEqual((self.ended(done), done.printed), ((7, "err"), "out\n2026-01-02 a b *\n"))

    def test_a_signal_is_passed_on(self):
        for turn in ("collection", "withdrawal"):
            process = self.start(turn, "sh", "-c", 'trap "echo stopped; exit 5" TERM; echo ready; while :; do sleep 0.1; done')
            self.assertEqual(process.stdout.readline(), "ready\n")
            process.terminate()
            self.assertEqual((self.ended(process)[0], process.printed), (5, "stopped\n"))
        process = self.start("collection", "sh", "-c", "echo ready; exec sleep 30")
        self.assertEqual(process.stdout.readline(), "ready\n")
        process.terminate()
        self.assertEqual(self.ended(process)[0], 128 + signal.SIGTERM)

    def test_the_locks_end_with_it(self):
        """Also when it leaves something running, or is killed."""
        self.ended(self.start("collection", "sh", "-c", "sleep 8 > /dev/null 2>&1 &"))
        self.assertEqual(self.ended(self.loader())[0], 0)
        self.assertEqual(self.last()["outcome"], "finished")
        process = self.start("collection", "sh", "-c", "echo ready; exec sleep 30")
        self.assertEqual(process.stdout.readline(), "ready\n")
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        self.last_run.unlink()
        self.assertEqual(self.ended(self.loader())[0], 0)
        self.assertEqual(self.last()["outcome"], "finished")

    def test_the_command_keeps_the_locks_when_the_script_is_killed_alone(self):
        for turn, held in (("collection", ("collection", "work")), ("withdrawal", ("numbers",))):
            with self.subTest(turn=turn):
                process = self.start(turn, "sh", "-c", "echo $$; exec sleep 6")
                command = int(process.stdout.readline())
                process.kill()
                process.wait()
                os.kill(command, 0)         # it is there
                self.assertEqual([self.is_free(lock) for lock in held], [False] * len(held))
                self.assertIn("nothing done: ", self.ended(self.loader())[1])
                os.kill(command, signal.SIGKILL)
                for lock in held:
                    self.until(lambda: self.is_free(lock))

    def test_one_that_was_left_alone_holds_up_the_next_collection_no_longer_than_any_other(self):
        first = self.start("collection", "sh", "-c", "echo $$; exec sleep 60")
        command = int(first.stdout.readline())
        first.kill()
        first.wait()
        began = time.time()
        self.assertEqual((self.ended(second := self.start("collection", "echo", "collected"))[0], second.printed), (0, "collected\n"))
        self.assertLess(time.time() - began, 15)        # OTHER_COLLECTION, LOADER_LEAVES and GRACE
        os.kill(command, 0)

    def test_collections_take_turns(self):
        first = self.start("collection", "sh", "-c", "echo ready; sleep 1.5; date +%s%N")
        self.assertEqual(first.stdout.readline(), "ready\n")
        second = self.start("collection", "date", "+%s%N")
        self.assertEqual(self.ended(second), (0, "another collection is under way, so this one waits for it"))
        self.ended(first)
        self.assertLess(int(first.printed), int(second.printed))

    def test_a_collection_does_not_wait_for_ever_for_another(self):
        first = self.start("collection", "sh", "-c", "echo ready; exec sleep 30")
        self.assertEqual(first.stdout.readline(), "ready\n")
        code, said = self.ended(second := self.start("collection", "echo", "collected"))
        self.assertEqual((code, second.printed), (0, "collected\n"))
        self.assertIn("the other collection did not end within 3 seconds. This one goes ahead beside it", said)

    def test_no_fault_of_the_locks_keeps_a_collection_from_its_work(self):
        self.state.write_text("in the place of the folder")
        code, said = self.ended(collection := self.start("collection", "echo", "collected"))
        self.assertEqual((code, collection.printed), (0, "collected\n"))
        self.assertIn("goes ahead", said)
        self.assertEqual(self.ended(self.start("withdrawal", "echo", "withdrawn"))[0], 1)

    def test_what_is_no_turn_is_refused(self):
        for turn in ((), ("collection",), ("withdrawal",), ("loader", "echo"), ("other", "echo"), ("--help",)):
            with self.subTest(turn=turn):
                self.assertEqual(self.ended(process := self.start(*turn))[0], 1)
                self.assertEqual((process.printed, self.state.exists()), ("", False))


class Loading(Turns):
    """Whole runs of the kaizen repository's own loader."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.real_publishing()
        cls.server.query(XOLOTL_SQL)

    def record(self, *rows):
        self.sql("INSERT INTO xolotl.exchanges FORMAT JSONEachRow\n" + "\n".join(map(json.dumps, rows)))

    def run_loader(self):
        code, said = self.ended(loader := self.start("loader"), 60)
        self.assertEqual(json.loads(loader.printed), self.last())
        self.assertIsNone(self.session())
        return code, self.last(), said

    def test_a_run_a_second_one_and_one_with_something_that_fails(self):
        hello = {"messages": [{"role": "user", "content": "First orchard"}]}
        self.record(exchange(1, request=hello, output=[said("Hi")], session_key="a" * 32))
        code, last, said_ = self.run_loader()
        self.assertEqual((code, last["outcome"], last["dagu run"], last["last finished"]), (0, "finished", "made-up-run", last["ended"]))
        self.assertEqual((last["steps"]["loader"]["finished"], last["steps"]["loader"]["sessions"]["published"]), (True, 1))
        self.assertRegex(said_, r"^running \S+ at [0-9a-f no]+")
        shown = "SELECT count(), min(generation) FROM conversations.current_messages"
        first = self.sql(shown)
        self.assertEqual(first, f"2\t{last['steps']['loader']['run']}")
        code, last, _ = self.run_loader()
        self.assertEqual((code, last["steps"]["loader"]["sessions"], self.sql(shown)), (0, {"old messages deleted": 0}, first))
        self.record(exchange(2, request='{"messages', session_key="b" * 32))
        code, last, _ = self.run_loader()
        self.assertEqual((code, last["outcome"], last["steps"]["loader"]["exchanges"]["failed"]), (0, "finished", 1))

    def test_a_fault_ends_the_run_failed(self):
        self.sql("RENAME TABLE xolotl.exchanges TO xolotl.gone")
        self.addCleanup(self.sql, "RENAME TABLE xolotl.gone TO xolotl.exchanges")
        code, last, said_ = self.run_loader()
        self.assertEqual((code, last["outcome"], last["last finished"]), (1, "failed", None))
        self.assertRegex(last["why"], r"^the loader did not finish: ClickHouseError: Code: 60\. UNKNOWN_TABLE in: ")
        self.assertIn(last["why"].strip(), said_)


class Embedding(Turns):
    """The actual publisher and embedder, with the embedding requests sent to a loopback stand-in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.real_publishing()
        cls.server.query(XOLOTL_SQL)
        cls.write(cls.made_up / "conversations/loader/embed.py", f"""import os, sys
from http.client import HTTPConnection
sys.path.insert(0, {str(KAIZEN / 'conversations/loader')!r})
import embed

port = int(os.environ["FIXTURE_GATEWAY_PORT"])
embed.HTTPSConnection = lambda host, timeout: HTTPConnection("127.0.0.1", port, timeout=timeout)
embed.REQUEST_PIECES = 1
embed.RETRY_DELAYS = (0, 0, 0)
embed.main()
""")

    def setUp(self):
        super().setUp()
        from test_embed import Gateway

        for table in ("xolotl.exchanges", "conversations_work.records", "conversations_work.items", "conversations.messages",
                      "conversations.published", "conversations.embeddings"):
            self.sql(f"TRUNCATE TABLE {table}")
        self.gateway = Gateway()
        self.port = self.enterContext(self.gateway.serve())
        hello = {"messages": [{"role": "user", "content": "First orchard"}]}
        self.sql("INSERT INTO xolotl.exchanges FORMAT JSONEachRow\n" + json.dumps(exchange(1, request=hello, output=[said("Hi")])))

    def start_embed(self, **environment):
        return self.start("loader", FIXTURE_GATEWAY_PORT=str(self.port), EMBED_API_KEY="stale-key",
                          EMBED_MODEL="wrong-model", EMBED_DIMENSIONS="4", EMBED_BASE_URL="http://127.0.0.1:1",
                          EMBED_ZERO_DATA_RETENTION="false", **environment)

    def counts(self):
        return self.sql("SELECT (SELECT count() FROM conversations.current_search_messages), "
                        "(SELECT count() FROM conversations.current_embeddings)")

    def test_embedding_failures_leave_published_messages_and_retry_next_time(self):
        for expected, options in (
            ("the embedding key cannot be read", {"NO_EMBED_KEY": "1"}),
            ("Xolotl embeddings returned HTTP 503", {}),
            ("Xolotl embeddings returned HTTP 429", {}),
            ("Xolotl embeddings did not confirm zero data retention", {}),
        ):
            with self.subTest(expected=expected):
                self.gateway.faults.update({**dict.fromkeys(range(1, 5), 503), **dict.fromkeys(range(5, 9), 429), 9: "missing"})
                process = self.start_embed(**options)
                code, said = self.ended(process)
                self.assertEqual((code, self.last()["outcome"], self.counts()), (1, "failed", "2\t0"))
                self.assertTrue(self.last()["steps"]["loader"]["finished"])
                self.assertIn(expected, self.last()["steps"]["embedder"]["fault"]["what"])
                self.assertIn("failed: the embedder did not finish: " + expected, said)
                self.assertEqual(self.asked_for_the_password()[-1], "kv get -field=api_key kv/xolotl/keys/devcontainer/kaizen")
                self.assertNotIn("made-up-gateway-key", process.printed + process.said)
        self.assertEqual(len(self.gateway.requests), 9)
        self.assertEqual(self.ended(self.start_embed())[0], 0)
        self.assertEqual((self.last()["steps"]["embedder"]["pieces stored"], self.counts()), (2, "2\t2"))
        for route, authorization, request in self.gateway.requests:
            self.assertEqual((route, authorization), ("/vercel/v1/embeddings", "Bearer made-up-gateway-key"))
            self.assertEqual((request["model"], request["dimensions"], request["providerOptions"]),
                             ("vercel/google/gemini-embedding-2", 1024, {"gateway": {"zeroDataRetention": True}}))

    def interrupted_in_request(self, kill):
        self.gateway.faults[2] = "wait"
        loader = self.start_embed()
        self.until(lambda: self.gateway.waiting.is_set() or loader.poll() is not None, seconds=30)
        if not self.gateway.waiting.is_set():
            self.fail(f"the loader ended before the second embedding request: {self.ended(loader)}")
        session = self.session()
        self.assertEqual(self.counts(), "2\t1")
        self.assertFalse(self.is_free("work"))
        self.assertFalse(self.is_free("numbers"))
        if kill:
            embedder, = self.steps()
            os.kill(embedder, signal.SIGSTOP)  # the launcher must escalate from SIGTERM to SIGKILL
        began = time.monotonic()
        self.collected(self.collection())
        self.assertLess(time.monotonic() - began, 6)
        self.assertEqual(self.ended(loader)[0], 0)
        last = self.last()
        self.assertEqual((last["outcome"], last["why"]), ("stopped", "a collection has its turn"))
        self.assertFalse(last["steps"]["embedder"]["finished"])
        if kill:
            self.assertIn("status -9", last["steps"]["embedder"]["ended"])
        else:
            self.assertEqual(last["steps"]["embedder"]["pieces stored"], 1)
        self.assertTrue(self.is_refused(session))
        self.assertEqual(self.counts(), "2\t1")

        self.gateway.resume.set()
        self.assertEqual(self.ended(self.start_embed())[0], 0)
        first, second, retried = self.gateway.inputs()
        self.assertNotEqual(first, second)
        self.assertEqual(second, retried)
        self.assertEqual((self.last()["steps"]["embedder"]["pieces stored"], self.counts()), (1, "2\t2"))

    def test_collection_stops_an_embedding_request_and_the_next_run_resumes(self):
        self.interrupted_in_request(kill=False)

    def test_collection_kills_an_unresponsive_embedder_and_the_next_run_resumes(self):
        self.interrupted_in_request(kill=True)


class WikiPage(Turns):
    """The commands with which the wiki page tells whether the store is up to date, as they stand there. The server, the vault and
    the two ways over SSH are stand-ins."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.real_publishing()

    def commands(self, holds):
        """What the one block of commands prints that holds this text."""
        page = (ROOT / "wiki" / "conversation-loader.md").read_text()
        block, = (textwrap.dedent(found) for found in re.findall(r"(?ms)^ *```sh\n(.*?)^ *```", page) if holds in found)
        client = " ".join(self.server.client)
        self.write(self.folder / ".claude/skills/clickhouse/scripts/chq.sh", f'exec {client} --query "$1"\n')
        self.write(self.folder / "bin" / "ssh", f'#!/bin/sh\nfor last; do :; done\nexec {client} --user conversations_reader --query "$last"\n')
        done = subprocess.run(["sh", "-c", block.replace("https://clickhouse.internal:8443", f"http://127.0.0.1:{self.server.http_port}")], capture_output=True, text=True, env={
            "PATH": f"{self.folder / 'bin'}:{self.shared / 'bin'}:{os.environ['PATH']}", "HOME": str(self.folder), "CONVERSATION_STORE_STATE": str(self.state)})
        self.assertEqual(done.stderr, "")
        return done.stdout.split("\n")[:-1]

    def test_an_exchange_in_parts_is_outstanding(self):
        self.server.query(XOLOTL_SQL)
        hello = {"messages": [{"role": "user", "content": "First orchard"}]}
        self.sql("INSERT INTO xolotl.exchanges FORMAT JSONEachRow\n" + json.dumps(exchange(1, request=hello, output=[said("Hi")])))
        self.assertEqual(self.ended(self.start("loader"), 60)[0], 0)
        self.assertEqual(self.commands("count(DISTINCT id)"), ["0"])
        self.assertEqual(self.commands("max(started_at)"), ["2026-06-01 10:00:01.250", "2026-06-01 10:00:01.250000000"])
        later = in_parts({**exchange(2, request=hello, output=[said("Hi")]), "started_at": "2026-06-01 11:00:00.250"}, 2)
        self.sql("INSERT INTO xolotl.exchange_parts FORMAT JSONEachRow\n" + "\n".join(map(json.dumps, later)))
        self.assertEqual(self.commands("count(DISTINCT id)"), ["1"])
        self.assertEqual(self.commands("max(started_at)"), ["2026-06-01 11:00:00.250", "2026-06-01 10:00:01.250000000"])
        # And one that is as old as what was read, which the newest times do not show.
        self.sql("INSERT INTO xolotl.exchanges FORMAT JSONEachRow\n" + json.dumps({**exchange(3, request=hello), "started_at": "2026-06-01 09:00:00.250"}))
        self.assertEqual(self.commands("count(DISTINCT id)"), ["2"])
        self.assertEqual(self.ended(self.start("loader"), 60)[0], 0)
        self.assertEqual(self.commands("count(DISTINCT id)"), ["0"])


class LongPause(Turns):
    def test_the_session_outlives_a_pause_of_more_than_a_minute(self):
        loader = self.loader('db.execute("SELECT 1"); time.sleep(63); db.execute("SELECT 1")')
        self.assertEqual(self.ended(loader, 100)[0], 0)
        self.assertEqual(self.last()["outcome"], "finished")


class NotSetUp(Turns):
    """The server before the store is there."""
    store = staticmethod(local_clickhouse)

    def fails_with(self, message, **environment):
        code, said = self.ended(self.start("loader", **environment))
        self.assertEqual(code, 1)
        self.assertRegex(said.splitlines()[-1], f"^failed: {message}")
        self.assertEqual((self.last()["outcome"], self.last()["steps"], self.session()), ("failed", {}, None))

    def test_a_run_ends_early_and_says_why(self):
        empty, nowhere = self.folder / "empty", "http://127.0.0.1:1"       # so the first two ask the server nothing
        empty.mkdir()
        self.fails_with(f"there is no loader in {empty}. It comes to main when the conversation store goes live", KAIZEN=str(empty), CLICKHOUSE_URL=nowhere)
        self.assertEqual(self.asked_for_the_password(), [])
        self.fails_with("the password of conversations_writer cannot be read at kv/homelab/clickhouse/conversations_writer in OpenBao. It is not there before the conversation store is set up: see ",
                        NO_PASSWORD="1", CLICKHOUSE_URL=nowhere)
        self.fails_with("the conversation store is not set up on the server, or not for this workspace: ClickHouse answers AUTHENTICATION_FAILED. See conversations/setup/homelab.md")
        self.sql("CREATE USER conversations_writer IDENTIFIED WITH no_password")
        self.fails_with("the conversation store is not set up on the server, or not for this workspace: ClickHouse answers (UNKNOWN_DATABASE|ACCESS_DENIED). See ")


if __name__ == "__main__":
    unittest.main()
