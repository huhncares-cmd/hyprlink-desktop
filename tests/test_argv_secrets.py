"""Private request data must reach helper processes via stdin, never via argv (/proc/<pid>/cmdline)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from unittest import mock

from hyprlink_desktop import ai_agent, ai_storage, config
from hyprlink_desktop.routes import ai as ai_routes
from hyprlink_desktop.routes import bridge as bridge_routes

from _base import IsolatedEnvTestCase


class _Req:
    """Minimal stand-in for routes.Request."""

    def __init__(self, body: dict | None = None, query: dict | None = None):
        self.body = body or {}
        self._query = query or {}
        self.auth = mock.Mock()

    def b(self, key, default=None):
        return self.body.get(key, default)

    def q(self, key, default=""):
        return self._query.get(key, default)


class RouteArgvTests(IsolatedEnvTestCase):
    def test_calendar_event_is_sent_on_stdin(self):
        body = {"title": "Doctor appointment", "date": "2026-12-24", "start": "10:00", "end": "11:00", "location": "Clinic"}
        done = subprocess.CompletedProcess([], 0, stdout='{"ok": true}', stderr="")
        with mock.patch.object(config, "calendar_agent_cmd", return_value=["python3", "/x/calendar-agent.py"]), \
                mock.patch.object(bridge_routes.subprocess, "run", return_value=done) as run:
            res = bridge_routes.calendar_event(_Req(body))
        self.assertEqual(res, {"ok": True})
        argv = run.call_args.args[0]
        self.assertEqual(argv[-2:], ["--add-event", "-"])
        self.assertNotIn("Doctor", " ".join(argv))
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["title"], "Doctor appointment")

    def test_session_search_query_is_sent_on_stdin(self):
        with mock.patch.object(ai_routes, "run_agent", return_value={"ok": True}) as agent:
            ai_routes.sessions(_Req(query={"q": "salary negotiation"}))
        args, kwargs = agent.call_args
        self.assertEqual(args[0], ["--sessions-stdin"])
        self.assertEqual(kwargs["stdin_data"], "salary negotiation")

    def test_memory_delete_filename_is_sent_on_stdin(self):
        with mock.patch.object(ai_routes, "run_agent", return_value={"ok": True}) as agent:
            ai_routes.memory_delete(_Req({"filename": "health-notes.md"}))
        args, kwargs = agent.call_args
        self.assertEqual(args[0], ["--delete-memory-stdin"])
        self.assertEqual(kwargs["stdin_data"], "health-notes.md")

    def test_invalid_session_ids_are_rejected_before_spawning(self):
        for bad in ("--clear", "../../etc", "ABC", "a b", "x" * 60, "abc"):
            with self.subTest(bad), mock.patch.object(ai_routes, "run_agent") as agent:
                code, _ = ai_routes.chat(_Req({"prompt": "hi", "session_id": bad}))
                self.assertEqual(code, 400)
                code2, _ = ai_routes.session_action(_Req({"id": bad, "action": "switch"}))
                self.assertEqual(code2, 400)
                agent.assert_not_called()

    def test_valid_session_id_is_accepted(self):
        sid = "2026-12-16-abcdef"
        self.assertTrue(ai_storage.is_valid_session_id(sid))
        with mock.patch.object(ai_routes, "run_agent", return_value={"ok": True, "history": []}) as agent:
            ai_routes.chat(_Req({"prompt": "hi", "session_id": sid}))
        self.assertIn(f"--session={sid}", agent.call_args.args[0])


class AgentCliStdinTests(IsolatedEnvTestCase):
    def _run_cli(self, argv: list[str], stdin: str) -> dict:
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["ai_agent", *argv]), mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                mock.patch.object(sys, "stdout", out):
            ai_agent.main()
        return json.loads(out.getvalue())

    def test_sessions_stdin_passes_query(self):
        with mock.patch.object(ai_agent, "list_sessions", return_value=[]) as ls:
            res = self._run_cli(["--sessions-stdin"], "  secret query \n")
        self.assertTrue(res["ok"])
        ls.assert_called_once_with("secret query")

    def test_delete_memory_stdin_passes_filename(self):
        with mock.patch.object(ai_agent, "delete_memory_entry", return_value={"ok": True}) as dm:
            self._run_cli(["--delete-memory-stdin"], "notes.md\n")
        dm.assert_called_once_with("notes.md")


if __name__ == "__main__":
    unittest.main()
