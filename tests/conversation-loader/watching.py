"""When a person is told that the conversation loader has stopped finishing, and the workflow conversation-loader-watch in a
Dagu of its own. `notify-send` is a stand-in: nothing is sent.

    python3 watching.py
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
WATCH = ROOT / "bin" / "conversation-loader-watch"
DAG = ROOT / "dags" / "conversation-loader-watch.yml"
STUB = """#!/bin/sh
[ -z "$NTFY_IS_DOWN" ] || exit 1
printf '%s\\0' "$@" > "{sent}.$(date +%s%N)"
"""


def ago(**given):
    return (datetime.now(timezone.utc) - timedelta(**given)).isoformat(timespec="seconds")


class Watch(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="watching-")))
        self.state = self.folder / "state"
        self.stub = self.folder / "bin" / "notify-send"
        self.stub.parent.mkdir()
        self.stub.write_text(STUB.replace("{sent}", str(self.folder / "sent")))
        self.stub.chmod(0o755)

    def last(self, **record):
        self.state.mkdir(exist_ok=True)
        (self.state / "last-run.json").write_text(json.dumps(record))

    def sent(self):
        messages = []
        for path in sorted(self.folder.glob("sent.*")):
            arguments = path.read_text().split("\0")[:-1]
            messages.append(dict(zip(arguments[::2], arguments[1::2])))
            path.unlink()
        return messages


class Watching(Watch):
    def watch(self, check=True, **environment):
        """Run the script, and give the message sent, if any. It leaves `last-run.json` as it was."""
        record = self.state / "last-run.json"
        before = (record.read_bytes(), record.stat().st_mtime_ns) if record.is_file() else None
        done = subprocess.run([WATCH], capture_output=True, text=True, env={
            "PATH": f"{self.stub.parent}:/usr/bin:/bin", "CONVERSATION_STORE_STATE": str(self.state), "DAG_RUN_ID": "watch-1", **environment})
        self.assertEqual(done.returncode == 0, check, done.stderr)
        self.assertEqual((record.read_bytes(), record.stat().st_mtime_ns) if record.is_file() else None, before)
        messages = self.sent()
        self.assertLessEqual(len(messages), 1)
        return messages[0]["--message"] if messages else None

    def told(self, **back):
        """Make it as long ago as this that a person was told."""
        (self.state / "told-stopped.json").write_text(json.dumps({"told": time.time() - timedelta(**back).total_seconds()}))

    def test_three_hours(self):
        self.last(outcome="finished", **{"last finished": ago(hours=2, minutes=59)})
        self.assertIsNone(self.watch())
        since = ago(hours=3, minutes=1)
        self.last(outcome="stopped", why="made-up reason", steps={"loader": {"hidden": ["made-up session"]}}, **{"last finished": since})
        message = self.watch()
        self.assertIn(f"No run has finished since {since[:10]} {since[11:16]} UTC.", message)
        self.assertIn("wiki page conversation-loader-watch", message)
        self.assertNotIn("made-up", message)

    def test_no_record_of_a_finished_run(self):
        for text in (None, "{", "[]", "null", json.dumps({"outcome": "stopped"}), json.dumps({"last finished": None}), json.dumps({"last finished": "made-up"})):
            with self.subTest(text=text):
                self.state.mkdir(exist_ok=True)
                (self.state / "told-stopped.json").unlink(missing_ok=True)
                (self.state / "last-run.json").unlink(missing_ok=True)
                if text is not None:
                    (self.state / "last-run.json").write_text(text)
                message = self.watch()
                self.assertIn("There is no record of a run that finished.", message)
                self.assertNotIn("made-up", message)

    def test_no_state_folder_and_a_file_that_cannot_be_read(self):
        self.assertIsNotNone(self.watch())
        (self.state / "told-stopped.json").unlink()
        (self.state / "last-run.json").mkdir()
        self.assertIsNotNone(self.watch())

    def test_a_run_that_failed_is_left_to_the_loader_for_three_hours(self):
        for finished in (ago(days=1), None):
            with self.subTest(finished=finished):
                self.last(outcome="failed", ended=ago(hours=2, minutes=59), **{"last finished": finished})
                self.assertIsNone(self.watch())
        self.last(outcome="failed", ended=ago(hours=3, minutes=1), **{"last finished": ago(days=1)})
        self.assertIsNotNone(self.watch())

    def test_once_a_day_while_it_lasts(self):
        self.last(outcome="stopped", **{"last finished": ago(days=3)})
        self.assertIsNotNone(self.watch())
        self.assertIsNone(self.watch())
        self.told(hours=23, minutes=59)
        self.assertIsNone(self.watch())
        self.told(hours=24, minutes=1)
        self.assertIsNotNone(self.watch())

    def test_a_finished_run_ends_the_stop_that_was_told(self):
        self.last(**{"last finished": ago(hours=9)})
        self.assertIsNotNone(self.watch())
        self.told(hours=5)
        # It finished after the person was told and has stopped again, with no watch in between
        self.last(**{"last finished": ago(hours=4)})
        self.assertIsNotNone(self.watch())

    def test_a_message_that_was_not_sent_is_not_recorded(self):
        self.assertIsNone(self.watch(check=False, NTFY_IS_DOWN="1"))
        self.assertFalse((self.state / "told-stopped.json").exists())
        self.assertIsNotNone(self.watch())


class Workflow(Watch):
    def test_it_runs_hourly_and_dagu_accepts_it(self):
        self.assertRegex(DAG.read_text(), r'(?m)^schedule: "7 \* \* \* \*"$')
        self.assertEqual(self.dagu("validate", str(DAG)).returncode, 0)

    def dagu(self, command, *arguments):
        home = self.folder / "dagu"
        home.mkdir(exist_ok=True)
        env = f"env:\n  - PATH: {json.dumps(f'{self.stub.parent}:{ROOT / 'bin'}:/usr/bin:/bin')}\n"
        (home / "base.yaml").write_text(env)
        (home / "config.yaml").write_text(f"skip_examples: true\nauth: {{mode: none}}\npaths:\n  dags_dir: {home / 'dags'}\n  base_config: {home / 'base.yaml'}\n")
        return subprocess.run(["dagu", command, "--config", str(home / "config.yaml"), *arguments], capture_output=True, text=True, timeout=90,
                              env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "DAGU_HOME": str(home)})

    def test_it_tells_of_an_old_state_folder_and_not_of_a_fresh_one(self):
        # Without its schedule: nothing here is to start by itself
        copy = self.folder / DAG.name
        copy.write_text(re.sub(r"(?m)^schedule:.*\n", "", DAG.read_text()))
        for run, since, messages in (("old", ago(days=1), 1), ("fresh", ago(minutes=5), 0)):
            self.state = self.folder / run
            self.last(outcome="finished", **{"last finished": since})
            done = self.dagu("start", "--run-id", run, str(copy), "--", f"STATE={self.state}")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(len(self.sent()), messages, done.stdout + done.stderr)
            self.assertEqual((self.state / "told-stopped.json").exists(), bool(messages))


if __name__ == "__main__":
    unittest.main()
