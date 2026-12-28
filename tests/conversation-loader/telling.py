"""What a person is told of the conversation loader, and how often. `notify-send` is a stand-in: nothing is sent.

    python3 telling.py
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

TELL = Path(__file__).resolve().parents[2] / "bin" / "conversation-loader-tell"
HOUR, DAY = 3600, 86_400
STUB = """#!/bin/sh
[ -z "$NTFY_IS_DOWN" ] || exit 1
for one; do printf '%s\\0' "$one"; done > "$SENT.$(date +%s%N)"
"""


class Telling(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="telling-")))
        self.state = self.folder / "state"
        (self.folder / "notify-send").write_text(STUB)
        (self.folder / "notify-send").chmod(0o755)
        self.number = 0

    def after(self, outcome, handler=None, check=True, *, multiple=False, **environment):
        """Run the script as the workflow does after a run with this outcome, and give the message sent, if any."""
        self.number += 1
        if outcome:
            self.state.mkdir(exist_ok=True)
            (self.state / "last-run.json").write_text(json.dumps({"dagu run": f"run-{self.number}", "steps": {}, **outcome}))
        done = subprocess.run([TELL, handler or ("failed" if outcome.get("outcome") == "failed" else "finished")], capture_output=True, text=True, env={
            "PATH": f"{self.folder}:/usr/bin:/bin", "SENT": str(self.folder / "sent"), "CONVERSATION_STORE_STATE": str(self.state), "DAG_RUN_ID": f"run-{self.number}", **environment})
        self.assertEqual(done.returncode != 0, not check, done.stderr)
        sent = []
        for path in sorted(self.folder.glob("sent.*")):
            arguments = path.read_text().split("\0")[:-1]
            sent.append(dict(zip(arguments[::2], arguments[1::2])))
            path.unlink()
        if multiple:
            return sent
        self.assertLessEqual(len(sent), 1)
        return sent[0] if sent else None

    def failed(self, why="made-up fault", **more):
        return self.after({"outcome": "failed", "why": why}, **more)

    def finished(self, exchanges=None, hidden=(), failed=(), **more):
        def named(sessions):
            return [{"session": session, "reason": reason, "since run": 1} for session, reason in sessions]
        return self.after({"outcome": "finished", "steps": {"loader": {"finished": True, "exchanges": {"read": 3, **(exchanges or {})}, "hidden": named(hidden), "failed": named(failed)}}}, **more)

    def pass_time(self, seconds):
        """Let everything that was noted lie further back."""
        def earlier(value, key=None):
            if isinstance(value, dict):
                return {name: earlier(one, name) for name, one in value.items()}
            return value - seconds if isinstance(value, float) else value
        (self.state / "told.json").write_text(json.dumps(earlier(json.loads((self.state / "told.json").read_text()))))

    # ---- Runs that failed

    def test_a_fault_is_told_at_once_and_then_once_a_day(self):
        message = self.failed()
        self.assertEqual((message["--title"], message["--priority"]), ("conversation-loader failed", "high"))
        self.assertEqual(message["--message"], "New conversations are not searchable until it runs again: made-up fault.\nThe wiki page conversation-loader in Dagu says what to do. Dagu run run-1.")
        for _ in range(3):
            self.pass_time(HOUR)
            self.assertIsNone(self.failed())
        self.assertIsNone(self.finished())
        self.assertIsNone(self.failed())            # it comes and goes
        self.pass_time(DAY - 3 * HOUR)
        self.assertIsNotNone(self.failed())
        self.assertIsNone(self.failed())

    def test_embedding_failure_reports_that_keyword_search_is_available(self):
        message = self.after({"outcome": "failed", "why": "the embedder did not finish: Xolotl embeddings returned HTTP 429",
                              "steps": {"loader": {"finished": True, "exchanges": {}, "hidden": [], "failed": []},
                                        "embedder": {"finished": False}}})
        self.assertEqual(message["--priority"], "high")
        self.assertIn("Published conversations are searchable by keyword.", message["--message"])
        self.assertIn("Xolotl embeddings returned HTTP 429", message["--message"])

    def test_publishing_troubles_are_told_while_embedding_keeps_failing(self):
        publisher = {"finished": True, "exchanges": {"failed: unknown format": 1}, "hidden": [],
                     "failed": [{"session": "made-up session", "reason": "not assembled", "since run": 1}]}
        run = {"outcome": "failed", "why": "the embedder did not finish: Xolotl embeddings returned HTTP 429",
               "steps": {"loader": publisher, "embedder": {"finished": False}}}

        failure, = self.after(run, multiple=True)
        self.assertEqual(failure["--title"], "conversation-loader failed")
        self.pass_time(HOUR)
        trouble, = self.after(run, multiple=True)
        self.assertIn("1 exchange(s) could not be read: unknown format.", trouble["--message"])
        self.assertIn("1 session(s) not brought up to date: not assembled.", trouble["--message"])
        self.assertNotIn("made-up session", trouble["--message"])

        self.pass_time(DAY)
        publisher["failed"].append({"session": "second session", "reason": "not assembled", "since run": 1})
        failure, = self.after(run, multiple=True)
        self.assertEqual(failure["--title"], "conversation-loader failed")
        self.pass_time(HOUR)
        trouble, = self.after(run, multiple=True)
        self.assertIn("2 session(s) not brought up to date: not assembled.", trouble["--message"])

    def test_refused_texts_get_scheduled_notices_after_a_finished_run(self):
        publisher = {"finished": True, "exchanges": {}, "failed": [], "hidden": []}
        embedder = {"finished": True, "refused texts": 120}
        done = {"outcome": "finished", "steps": {"loader": publisher, "embedder": embedder}}
        failed = {"outcome": "failed", "why": "the embedder did not finish", "steps": {
            "loader": publisher, "embedder": {"finished": False, "refused texts": 900}}}

        self.assertIsNone(self.after(done))
        self.pass_time(HOUR / 2)
        failure, = self.after(failed, multiple=True)
        self.assertNotIn("900", failure["--message"])
        self.pass_time(HOUR / 2)
        notice, = self.after(done, multiple=True)
        self.assertIn("120 text(s) refused by the embedding service and searchable by keyword.", notice["--message"])
        self.assertIsNone(self.after(done))
        self.pass_time(DAY)
        self.assertIsNone(self.after(done))
        embedder["refused texts"] = 121
        self.assertIn("121 text(s)", self.after(done)["--message"])
        self.pass_time(7 * DAY)
        self.assertIn("121 text(s)", self.after(done)["--message"])
        embedder["refused texts"] = 0
        self.assertIsNone(self.after(done))
        self.assertEqual(json.loads((self.state / "told.json").read_text())["troubles"], {})

    def test_an_unfinished_publisher_does_not_read_or_clear_trouble_counts(self):
        self.finished({"failed: unknown format": 1})
        previous = json.loads((self.state / "told.json").read_text())["troubles"]
        self.assertTrue(previous)
        failure, = self.after({"outcome": "failed", "why": "publishing stopped",
                               "steps": {"loader": {"finished": False, "run": 7}}}, multiple=True)
        self.assertIn("publishing stopped", failure["--message"])
        self.assertEqual(json.loads((self.state / "told.json").read_text())["troubles"], previous)

    def test_another_fault_is_told_at_once(self):
        self.assertIsNotNone(self.failed())
        self.assertIn("another fault", self.failed("another fault")["--message"])
        self.assertIsNone(self.failed())
        self.assertIsNone(self.failed("another fault"))

    def test_a_run_that_ended_without_a_report_is_told(self):
        """Such as one that Dagu ended at its time limit. What an earlier run left says nothing about it."""
        said = "it ran into its time limit, or ended without a report"
        self.assertIn(said, self.after({}, "failed")["--message"])
        self.after({"outcome": "failed", "why": "made-up fault"}, "failed")
        self.pass_time(2 * DAY)
        self.assertIn(said, self.after({}, "failed")["--message"])
        self.pass_time(2 * DAY)
        self.assertIn(said, self.after({"outcome": "stopped", "why": "it was asked to stop"}, "failed")["--message"])

    def test_a_message_that_was_not_sent_is_sent_later(self):
        self.failed(check=False, NTFY_IS_DOWN="1")
        self.assertIsNotNone(self.failed())

    # ---- What cannot be loaded

    def test_what_comes_right_within_an_hour_is_not_told(self):
        self.assertIsNone(self.finished({"failed: made-up reason": 1}))
        self.pass_time(HOUR / 2)
        self.assertIsNone(self.finished({"failed: made-up reason": 1}))
        self.assertIsNone(self.finished())
        self.pass_time(HOUR)
        self.assertIsNone(self.finished({"failed: made-up reason": 1}))

    def test_what_lasts_is_told_in_one_message_without_a_name(self):
        troubles = dict(exchanges={"failed": 3, "failed: made-up reason": 2, "failed: another reason": 1, "skipped": 4, "waiting for a part": 1},
                        hidden=(("xolotl/client/a", "a secret name"), ("xolotl/client/b", "a secret name")), failed=(("xolotl/client/c", "not assembled"),))
        self.assertIsNone(self.finished(**troubles))
        self.pass_time(HOUR)
        message = self.finished(**troubles)
        self.assertEqual((message["--title"], message["--priority"]), ("Conversation store: some search results may be missing", "default"))
        self.assertEqual(message["--message"].splitlines(), [
            "1 exchange(s) could not be read: another reason.", "2 exchange(s) could not be read: made-up reason.", "2 session(s) hidden from search: a secret name.",
            "1 session(s) not brought up to date: not assembled.", "These problems have lasted at least an hour.",
            "The wiki page conversation-loader in Dagu says what to do. Dagu run run-2."])
        self.assertNotIn("xolotl/", json.dumps(message))
        for _ in range(4 * 24 * 6):         # and then not on each run
            if _ % 96 == 0:
                self.pass_time(DAY)
                self.assertIsNone(self.finished(**troubles))
        self.pass_time(DAY)
        self.assertIsNotNone(self.finished(**troubles))         # a week has passed

    def test_more_of_it_is_told_but_once_a_day(self):
        self.finished({"failed: made-up reason": 1})
        self.pass_time(HOUR)
        self.assertIsNotNone(self.finished({"failed: made-up reason": 1}))
        more = dict(exchanges={"failed: made-up reason": 2}, hidden=(("a", "made up"),))
        self.pass_time(2 * HOUR)
        self.assertIsNone(self.finished(**more))
        self.pass_time(DAY - 2 * HOUR)
        self.assertIn("2 exchange(s)", self.finished(**more)["--message"])
        self.pass_time(2 * DAY)
        self.assertIsNone(self.finished(**more))
        self.assertIsNone(self.finished({"failed: made-up reason": 1}))         # less of it is no news

    def test_a_run_that_did_nothing_tells_nothing_and_forgets_nothing(self):
        self.finished({"failed: made-up reason": 1})
        held = (self.state / "told.json").read_text()
        self.assertIsNone(self.after({"outcome": "stopped", "why": "a collection has its turn"}))
        self.assertIsNone(self.after({}, "finished"))           # skipped: the report is of an earlier run
        self.assertEqual(json.loads((self.state / "told.json").read_text())["troubles"], json.loads(held)["troubles"])

    def test_the_first_run_of_all(self):
        self.assertIsNone(self.after({}, "finished"))
        self.assertIsNone(self.finished())

    def test_it_takes_one_of_two_words(self):
        for given in ([], ["other"], ["failed", "finished"]):
            done = subprocess.run([TELL, *given], capture_output=True, text=True, env={"CONVERSATION_STORE_STATE": str(self.state)})
            self.assertEqual((done.returncode, self.state.exists()), (1, False))


if __name__ == "__main__":
    unittest.main()
