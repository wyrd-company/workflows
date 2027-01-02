"""The workflow conversation-loader in a Dagu of its own, on a local ClickHouse. `notify-send` is a stand-in.

    KAIZEN=… CLICKHOUSE_BINARY=… python3 workflow.py [class or test]

The variables and the stand-ins are those of turns.py.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import shutil
import signal
import subprocess
import time
import unittest

from turns import KAIZEN, ROOT, SLOW, LoaderThatStays, Turns
from made_up import XOLOTL_SQL, exchange, said

DAG = ROOT / "dags" / "conversation-loader.yml"


class Workflow(Turns):
    def setUp(self):
        super().setUp()
        self.dagu_home, self.sent, self.trace = (self.folder / name for name in ("dagu", "sent", "trace"))
        self.dagu_home.mkdir()
        self.write(self.folder / "bin" / "notify-send", f'#!/bin/sh\necho "$*" >> {self.sent}\n')
        env = {"PATH": f"{self.folder / 'bin'}:{self.shared / 'bin'}:{ROOT / 'bin'}:{os.environ['PATH']}", "CONVERSATION_STORE_STATE": self.state,
               "CLICKHOUSE_URL": f"http://127.0.0.1:{self.server.http_port}", "WORK": SLOW}
        self.write(self.dagu_home / "base.yaml", "env:\n" + "".join(f"  - {name}: {json.dumps(str(value))}\n" for name, value in env.items()))
        self.write(self.dagu_home / "config.yaml", f"skip_examples: true\nauth: {{mode: none}}\npaths:\n  dags_dir: {self.folder / 'dags'}\n  base_config: {self.dagu_home / 'base.yaml'}\n")
        self.dag = self.folder / "dags" / "conversation-loader.yml"
        # Without its schedule, or a test's scheduler would start a run of its own at a quarter of an hour
        self.write(self.dag, re.sub(r"(?m)^schedule:.*\n", "", DAG.read_text()))
        self.addCleanup(self.end_steps)

    def dagu(self, command, *arguments, dag=None):
        """`arguments` before the workflow's name, and what stands behind `--` after it."""
        options = [one for one in arguments if "=" not in one]
        given = [one for one in arguments if "=" in one]
        return subprocess.run(["dagu", command, *options, *(["--config", str(self.dagu_home / "config.yaml")]), str(dag or self.dag), *(["--", *given] if given else [])],
                              capture_output=True, text=True, timeout=90, env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "DAGU_HOME": str(self.dagu_home)})

    def status(self, run, dag=None):
        shown = self.dagu("status", "--run-id", run, dag=dag)
        found = re.search(r"Result: (\w+)", shown.stdout + shown.stderr)
        return found[1] if found else None

    def messages(self):
        return self.sent.read_text().splitlines() if self.sent.exists() else []

    def scheduler(self):
        """The part of Dagu that starts what is queued."""
        process = subprocess.Popen(["dagu", "scheduler", "--config", str(self.dagu_home / "config.yaml")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, process_group=0,
                                   env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "DAGU_HOME": str(self.dagu_home), "DAGU_SCHEDULER_PORT": "0"})
        self.addCleanup(process.wait)
        self.addCleanup(os.killpg, process.pid, signal.SIGTERM)
        return process


class Runs(Workflow):
    def test_a_good_run_tells_nobody(self):
        self.dagu("start", "--run-id", "good", f"KAIZEN={self.made_up}")
        self.assertEqual((self.status("good"), self.last()["outcome"], self.last()["dagu run"], self.messages()), ("Succeeded", "finished", "good", []))
        self.assertTrue((self.state / "told.json").exists())

    def test_a_run_before_the_store_is_there_fails_early_and_is_told_once(self):
        empty = self.folder / "empty"
        empty.mkdir()
        for run in ("first", "second"):
            self.dagu("start", "--run-id", run, f"KAIZEN={empty}")
            self.assertEqual(self.status(run), "Failed")
        message, more = self.messages()
        self.assertIn(f"it runs again: there is no loader in {empty}. It comes to main when the conversation store goes live.", message)
        self.assertIn("Dagu run first.", more)
        self.assertEqual(self.asked_for_the_password(), [])

    def test_it_runs_main_every_15_minutes(self):
        self.assertRegex(DAG.read_text(), r'(?m)^schedule: "\*/15 \* \* \* \*"$')
        self.assertIn("\n  - KAIZEN: /workspace/kaizen/kaizen/main\n", DAG.read_text())
        self.assertEqual(self.dagu("validate", dag=DAG).returncode, 0)


class Stops(Workflow):
    def test_a_run_that_dagu_stops_leaves_nothing(self):
        """As a withdrawal does before it is queued."""
        started = self.start_in_background("stopped")
        self.until(self.at_work)
        session = self.session()
        began = time.monotonic()
        self.dagu("stop", "--run-id", "stopped")
        started.wait(timeout=30)
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual((self.status("stopped"), self.last()["outcome"], self.steps(), self.messages()), ("Aborted", "stopped", [], []))
        self.dagu("start", "--run-id", "next", f"KAIZEN={self.made_up}")
        self.assertEqual((self.last()["outcome"], self.is_refused(session), self.session()), ("finished", True, None))

    def start_in_background(self, run):
        process = subprocess.Popen(["dagu", "start", "--config", str(self.dagu_home / "config.yaml"), "--run-id", run, str(self.dag), "--", f"KAIZEN={self.made_up}"], process_group=0,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "DAGU_HOME": str(self.dagu_home)})
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_a_run_that_dagu_kills_at_its_limit_is_told_also_when_the_loader_stays(self):
        """Dagu kills conversation-loader-turn alone. The loader ignores that it is asked to stop, and no other starts beside it."""
        text, count = re.subn(r"timeout_sec: 23400", "timeout_sec: 4", self.dag.read_text())
        self.assertEqual(count, 1)
        self.write(self.dag, text)
        base = self.dagu_home / "base.yaml"
        base.write_text(base.read_text().replace(json.dumps(SLOW), json.dumps(LoaderThatStays.IGNORES)))
        started = self.start_in_background("long")
        started.wait(timeout=30)
        self.assertEqual(self.status("long"), "Failed")
        self.assertTrue(self.steps())
        self.assertEqual(self.ended(self.loader()), (0, "nothing done: a collection or another run has its turn"))
        self.assertIn("it ran into its time limit, or ended without a report", self.messages()[0])


class Queue(Workflow):
    def test_a_withdrawal_in_the_queue_waits_for_the_loader(self):
        other = self.folder / "dags" / "withdrawal.yml"
        self.write(other, f"queue: conversation-store\nsteps:\n  - run: conversation-loader-turn withdrawal sh -c 'date +%s.%N > {self.trace}.new && mv {self.trace}.new {self.trace}'\n")
        self.scheduler()
        self.dagu("enqueue", "--run-id", "load", f"KAIZEN={self.made_up}")
        self.dagu("enqueue", "--run-id", "withdraw", dag=other)
        self.until(self.trace.exists, 60)
        self.until(lambda: self.status("withdraw", other) == "Succeeded")       # or Dagu still writes when its folder goes
        ended = self.last()["ended"]
        self.assertEqual((self.last()["dagu run"], self.last()["outcome"]), ("load", "finished"))       # it was not stopped
        self.assertGreaterEqual(float(self.trace.read_text()), time.mktime(time.strptime(ended[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone - 1)


class Collecting(Workflow):
    """The workflow kaizen-collect with the kaizen repository's collection, on exchanges that are made up, into a store folder
    of the test. No bucket is set, and `aws` is a stand-in that must not be called."""
    MORE_COLUMNS = """finished_at DateTime64(3, 'UTC'), provider String, upstream_model String, latency_ms UInt32, streamed Bool, input_tokens UInt32, output_tokens UInt32,
        cached_tokens UInt32, cache_write_tokens UInt32, context_tokens UInt32, context_window UInt32, cost Float64, tool_calls Array(String), response_truncated Bool"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server.query(XOLOTL_SQL)
        cls.server.query("ALTER TABLE xolotl.exchanges " + ", ".join(f"ADD COLUMN {column.strip()}" for column in re.split(r",(?![^(]*\))", cls.MORE_COLUMNS)))

    def setUp(self):
        super().setUp()
        self.day = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
        call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls gone"}}
        result = {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "Exit code 2\nls: cannot access 'gone': No such file or directory"}
        history = [{"role": "user", "content": "List it"}, {"role": "assistant", "content": [call]}, {"role": "user", "content": [result]}]
        rows = [exchange(1, request={"messages": history[:1]}), exchange(2, request={"messages": history}),
                exchange(3, "/v1/responses", request={"input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Hello"}]}]}, output=[said("Hi")], session_key="c" * 32)]
        self.sql("TRUNCATE TABLE xolotl.exchanges")
        self.sql("INSERT INTO xolotl.exchanges FORMAT JSONEachRow\n" + "\n".join(json.dumps({**row, "started_at": f"{self.day} 10:00:0{number}"}) for number, row in enumerate(rows)))
        self.write(self.folder / "bin" / "aws", f'#!/bin/sh\necho "$*" >> {self.folder / "aws"}\nexit 99\n')
        self.write(self.folder / "query", "#!/bin/sh\nexec " + " ".join(self.server.client) + "\n")
        self.collect = {"KAIZEN_COLLECT_DIR": str(KAIZEN / "collect"), "KAIZEN_BUCKET": "", "KAIZEN_FIRST_DAY": self.day, "CHQ": str(self.folder / "query")}

    def without(self, store, day):
        """What the workflow ran before collection took turns."""
        done = subprocess.run([ROOT / "bin" / "kaizen-collect-run"], capture_output=True, text=True, timeout=90, env={
            "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}", "HOME": os.environ["HOME"], **self.collect, "KAIZEN_STORE": str(store), "DAY": day})
        return done.returncode, done.stdout

    def with_turns(self, store, day, run):
        base = self.dagu_home / "base.yaml"
        before = base.read_text()
        base.write_text(before + "".join(f"  - {name}: {json.dumps(value)}\n" for name, value in {**self.collect, "KAIZEN_STORE": str(store)}.items()))
        dag = self.folder / "dags" / "kaizen-collect.yml"
        self.write(dag, (ROOT / "dags" / "kaizen-collect.yml").read_text())
        self.dagu("start", "--run-id", run, f"DAY={day}", dag=dag)
        base.write_text(before)
        printed, = (self.dagu_home / "logs" / "kaizen-collect").rglob(f"*{run}*/**/*.out")
        return 0 if self.status(run, dag) == "Succeeded" else 1, printed.read_text()

    def result(self, store, ran):
        """All that a collection leaves and prints, but for the times it took."""
        code, printed = ran
        lines = [json.loads(line) for line in printed.splitlines()]
        manifests = [json.loads(path.read_text()) for path in sorted((store / "days").iterdir())]
        for one in [*lines, *manifests]:
            for name in ("collected_at", "seconds"):
                one.pop(name, None)
        files = {str(path.relative_to(store)): path.read_bytes() for path in sorted(store.rglob("*")) if path.is_file() and path.parent.name != "days"}
        return code, lines, manifests, files

    def test_a_day_it_already_collected_gives_the_same_result(self):
        first, before, after, late = (self.folder / name for name in ("first", "before", "after", "late"))
        ran = self.without(first, "")
        self.assertEqual((ran[0], json.loads(ran[1].splitlines()[-1])), (0, {"collected": [self.day], "failed": None, "not_reached": []}))
        for store in (before, after, late):
            shutil.copytree(first, store)
        expected = self.result(before, self.without(before, self.day))
        self.assertEqual({name: table["rows"] for name, table in expected[2][0]["tables"].items()}, {"meta": 3, "turns": 2, "tools": 1})
        self.assertEqual(self.result(after, self.with_turns(after, self.day, "again")), expected)
        self.assertEqual(self.asked_for_the_password(), [])
        # And once a loader run was killed in a statement.
        self.killed(SLOW)
        self.assertEqual(self.result(late, self.with_turns(late, self.day, "after-a-loader")), expected)
        self.assertIsNone(self.session())
        self.assertFalse((self.folder / "aws").exists())

    def test_a_day_not_collected_yet_and_nothing_left_to_do(self):
        before, after = self.folder / "before", self.folder / "after"
        self.assertEqual(self.result(after, self.with_turns(after, "", "new")), self.result(before, self.without(before, "")))
        held = self.result(after, (0, ""))
        self.assertEqual([json.loads(line) for line in self.with_turns(after, "", "none")[1].splitlines()], [{"collected": [], "failed": None, "not_reached": []}])
        self.assertEqual(self.result(after, (0, "")), held)

    def test_a_collection_that_fails_fails_the_run(self):
        self.collect["KAIZEN_COLLECT_DIR"] = str(self.folder / "nowhere")
        self.assertEqual(self.with_turns(self.folder / "store", "", "fails"), (1, ""))


if __name__ == "__main__":
    unittest.main()
