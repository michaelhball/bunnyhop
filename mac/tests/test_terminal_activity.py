import subprocess
import unittest
from unittest.mock import patch

from mac import terminal_activity as activity

# pid, parent, process group, foreground group, terminal, state, command line
ROWS = """
  100   1   100   101 ttys001 Ss   login -pfl me /bin/zsh
  101 100   101   101 ttys001 S+   -zsh
  200  50   200   200 ttys002 Ss+  /opt/homebrew/bin/fish
  300  50   300   301 ttys003 Ss   /opt/homebrew/bin/fish
  301 300   301   301 ttys003 S+   /opt/homebrew/bin/fish -l
  400  50   400   401 ttys004 Ss   /bin/zsh
  401 400   401   401 ttys004 S+   python3 train.py --epochs 3
  402 401   401   401 ttys004 S+   python3 -c import worker
  500  50   500   501 ttys005 Ss   /bin/zsh
  501 500   501   501 ttys005 S+   bash ./build.sh
  600  50   600   600 ttys006 Ss+  fish -c sleep 60
  700  50   700   701 ttys007 Ss   /bin/zsh
  701 700   701   701 ttys007 S+   claude --resume
  800  50   800   801 ttys008 Ss   -fish
  801 800   801   801 ttys008 S+   bash /usr/local/bin/attach
  802 801   801   801 ttys008 S+   tmux attach -t work
  900  50   900   901 ttys009 Ss   /bin/zsh
  901 900   901   901 ttys009 T+   vim notes.txt
 1000  50  1000  1000 ttys010 Ss+  /opt/homebrew/bin/fish --init-command source "/Applications/Visual Studio Code.app/x.fish"
 1100  50  1100  1101 ttys011 Ss   /bin/zsh
 1101 1100 1101  1101 ttys011 S+   /Users/me/.local/share/claude/versions/2.1.335
 1200  50  1200  1201 ttys012 Ss   /bin/zsh
 1201 1200 1201  1201 ttys012 S+   bash -lc make
"""


class ForegroundProgramsTest(unittest.TestCase):
    @patch.object(activity.os.path, "exists", return_value=True)
    @patch.object(activity.subprocess, "check_output", return_value=ROWS)
    def test_shells_at_their_prompt_are_idle_and_agents_are_named_for_their_own_status(self, run, exists):
        ttys = [f"/dev/ttys{n:03}" for n in range(1, 13)]
        self.assertEqual(activity.foreground_programs(ttys), {
            "/dev/ttys004": "python3",
            "/dev/ttys005": "bash",
            "/dev/ttys006": "fish",
            "/dev/ttys007": "claude",
            "/dev/ttys008": "tmux",
            "/dev/ttys011": "claude",
            "/dev/ttys012": "bash",
        })
        self.assertEqual(run.call_args.args[0][:4], ["/bin/ps", "-ww", "-t", ",".join(t[5:] for t in ttys)])

    @patch.object(activity.os.path, "exists", side_effect=lambda tty: tty != "/dev/ttys002")
    @patch.object(activity.subprocess, "check_output", return_value="")
    def test_closed_terminals_are_left_out_of_the_ps_query(self, run, exists):
        self.assertEqual(activity.foreground_programs(["/dev/ttys001", "/dev/ttys002", "bogus"]), {})
        self.assertEqual(run.call_args.args[0][3], "ttys001")
        run.reset_mock()
        self.assertEqual(activity.foreground_programs(["/dev/ttys002"]), {})
        run.assert_not_called()

    @patch.object(activity.time, "monotonic", return_value=10)
    @patch.object(activity, "foreground_programs", return_value={"/dev/ttys004": "python3"})
    def test_snapshot_reads_at_most_every_third_of_a_second_unless_a_new_terminal_is_requested(self, read, clock):
        cache = activity.TerminalActivity()
        self.assertEqual(cache.snapshot(["/dev/ttys004", "/dev/ttys001"]), {"/dev/ttys004": "python3"})
        self.assertEqual(cache.snapshot(["/dev/ttys004"]), {"/dev/ttys004": "python3"})
        self.assertEqual(read.call_count, 1)
        cache.snapshot(["/dev/ttys009"])
        self.assertEqual(read.call_count, 2)
        clock.return_value += 0.2
        cache.snapshot(["/dev/ttys009"])
        self.assertEqual(read.call_count, 2)
        # Terminals asked about by another request a moment ago are read together.
        cache.snapshot(["/dev/ttys004"])
        self.assertEqual(read.call_count, 2)
        clock.return_value += 0.1
        cache.snapshot(["/dev/ttys009"])
        self.assertEqual(set(read.call_args.args[0]), {"/dev/ttys001", "/dev/ttys004", "/dev/ttys009"})
        # Terminals nobody has asked about for two seconds are left out.
        clock.return_value += 2
        cache.snapshot(["/dev/ttys009"])
        self.assertEqual(set(read.call_args.args[0]), {"/dev/ttys009"})
        clock.return_value += 0.3
        read.side_effect = subprocess.TimeoutExpired("ps", 2)
        self.assertEqual(cache.snapshot(["/dev/ttys009"]), {})


if __name__ == "__main__":
    unittest.main()
