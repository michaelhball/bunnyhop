import json
import subprocess
import unittest
from unittest.mock import patch

from mac import claude_activity as activity


class ClaudeActivityTest(unittest.TestCase):
    @patch.object(activity.shutil, "which", return_value="/example/claude")
    @patch.object(activity.subprocess, "check_output")
    def test_only_live_foreground_interactive_sessions_contribute_status(self, run, which):
        sessions = [{"pid": i, "kind": "interactive", "status": state, "name": "private"}
                    for i, state in enumerate(["busy", "waiting", "idle", "busy", "waiting", "unknown"], 1)]
        sessions += [{"kind": "background", "pid": 7, "status": "busy"}, {"kind": "interactive", "pid": "x"}]
        run.side_effect = [json.dumps(sessions), "1 0 1 1 ttys1 S+ claude\n2 0 2 2 ttys2 S+ claude\n"
                                                 "3 0 3 3 ttys3 S+ claude\n4 0 4 9 ttys4 S claude\n5 0 5 5 ttys5 T claude\n"]
        self.assertEqual(activity.terminal_activity(activity.agent_sessions()),
                         {"/dev/ttys1": "busy", "/dev/ttys2": "waiting", "/dev/ttys3": "idle"})
        self.assertEqual(run.call_args_list[0].args[0], ["/example/claude", "agents", "--json"])
        self.assertEqual(run.call_args_list[1].args[0][2:4], ["-p", "1,2,3,4,5"])

    @patch.object(activity.shutil, "which", return_value="/example/claude")
    @patch.object(activity.subprocess, "check_output")
    def test_idle_prompt_wins_over_busy_subagent_even_in_same_foreground_job(self, run, which):
        rows = [{"pid": 70, "kind": "interactive", "status": "idle"},
                {"pid": 71, "kind": "interactive", "status": "busy"},
                {"pid": 72, "kind": "background", "status": "busy"}]
        run.side_effect = [json.dumps(rows), "71 70 70 70 ttys9 S+ claude\n70 1 70 70 ttys9 S+ claude\n"]
        self.assertEqual(activity.terminal_activity(activity.agent_sessions()), {"/dev/ttys9": "idle"})

    @patch.object(activity.shutil, "which", return_value="/example/claude")
    @patch.object(activity.subprocess, "check_output")
    def test_claude_app_sessions_report_by_session_id_without_a_terminal(self, run, which):
        rows = [{"pid": 80, "kind": "interactive", "status": "busy", "sessionId": "ABC-1"},
                {"pid": 81, "kind": "interactive", "status": "waiting", "sessionId": "def-2", "agentId": "helper"},
                {"pid": 82, "kind": "interactive", "status": "idle"}]
        run.return_value = json.dumps(rows)
        self.assertEqual(activity.session_activity(activity.agent_sessions()), {"abc-1": "busy"})

    @patch.object(activity, "registry_stamp", return_value=())
    @patch.object(activity, "Thread")
    @patch.object(activity.time, "monotonic", return_value=100)
    @patch.object(activity, "agent_sessions", return_value=[{"pid": 1, "status": "busy", "sessionId": "s1"}])
    @patch.object(activity, "terminal_activity", return_value={"/dev/a": "busy"})
    def test_cached_reads_never_wait_and_recycled_terminals_get_a_new_identity(self, read, sessions, clock, worker, stamp):
        cache = activity.ClaudeActivity()
        panes = {"/dev/a": ("41-100", "%1")}
        def finish():
            args = worker.call_args.kwargs
            args["target"](*args["args"])
        self.assertEqual(cache.snapshot(panes), {})
        self.assertEqual(cache.snapshot(panes), {})
        self.assertEqual(worker.call_count, 1)
        read.assert_not_called()
        finish()
        self.assertEqual(cache.snapshot(panes), {("41-100", "%1"): "busy"})
        self.assertEqual(cache.by_session(), {"s1": "busy"})
        clock.return_value += 2
        self.assertEqual(cache.snapshot(panes), {("41-100", "%1"): "busy"})
        self.assertEqual(worker.call_count, 1)
        clock.return_value += 2
        stamp.return_value = ("changed",)
        cache.snapshot(panes)
        read.return_value = {"/dev/a": "waiting"}
        finish()
        self.assertEqual(cache.snapshot(panes), {("41-100", "%1"): "waiting"})
        clock.return_value += 2
        other = {"/dev/a": ("42-101", "%1")}
        self.assertNotIn(other["/dev/a"], cache.snapshot(other))
        sessions.side_effect = subprocess.TimeoutExpired("claude", 4)
        finish()
        self.assertEqual(cache.snapshot(other), {})
        self.assertEqual(cache.by_session(), {})
        clock.return_value += 45
        cache.snapshot(other)
        self.assertEqual(worker.call_count, 4)

    @patch.object(activity, "registry_stamp", return_value=())
    @patch.object(activity, "Thread")
    @patch.object(activity.time, "monotonic", return_value=100)
    @patch.object(activity, "agent_sessions", return_value=[{"pid": 1, "status": "idle", "sessionId": "s1"}])
    @patch.object(activity, "terminal_activity", return_value={"/dev/ttys4": "idle"})
    def test_sessions_outside_tmux_refresh_by_session_and_by_terminal(self, terminals, sessions, clock, worker, stamp):
        cache = activity.ClaudeActivity()
        self.assertEqual(cache.snapshot({}), {})
        worker.assert_not_called()
        self.assertEqual(cache.by_session(), {})
        args = worker.call_args.kwargs
        args["target"](*args["args"])
        self.assertEqual(cache.by_session(), {"s1": "idle"})
        self.assertEqual(cache.by_terminal({"/dev/ttys4", "/dev/ttys5"}), {"/dev/ttys4": "idle"})
        self.assertEqual(cache.snapshot({}), {})
