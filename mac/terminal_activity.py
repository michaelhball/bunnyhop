"""Find terminals where a program, rather than the terminal's own shell, runs in the foreground."""
import os
import subprocess
import time
from threading import Lock

OPTIONS = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, text=True)
# Agents report their own status. A tmux client mirrors the tmux window it shows.
OWN_STATUS = {"claude", "codex", "opencode", "tmux"}
SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh", "nu", "xonsh", "elvish", "pwsh"}


def program_name(argv0):
    return os.path.basename(argv0).lstrip("-")


def own_status(args):
    """Name a program that reports its own status: an agent, or a tmux client showing a tmux window."""
    # Claude Code can run as a binary named after its version, inside its versions folder.
    if "/claude/versions/" in args[0]:
        return "claude"
    return program_name(args[0]) if program_name(args[0]) in OWN_STATUS else None


def runs_command(args):
    """Whether a shell was given a command with -c, alone or combined as in -lc, or with --command."""
    return any(arg.startswith("--command") or (arg.startswith("-") and not arg.startswith("--") and "c" in arg)
               for arg in args[1:])


def at_prompt(args, own_shell):
    """Whether a shell waits at its prompt.

    The terminal's own shell may carry options with values, such as the shell integration file that VS Code passes,
    so only a command given with -c makes it busy. A shell started inside the terminal must have options alone: any
    other word is a script to run.
    """
    if program_name(args[0]) not in SHELLS or runs_command(args):
        return False
    return own_shell or all(arg.startswith("-") for arg in args[1:])


def foreground_programs(ttys):
    """Return {tty: program name} for each terminal where pressing Return would not reach a shell prompt.

    A job that contains a program in OWN_STATUS is named by that program, so callers can show its own status.
    """
    # ps rejects the whole list when one terminal has closed.
    names = sorted(tty.removeprefix("/dev/") for tty in ttys if tty.startswith("/dev/tty") and os.path.exists(tty))
    if not names:
        return {}
    # Listing only these terminals keeps ps fast. A parent missing from the list runs outside the terminal.
    rows = subprocess.check_output(["/bin/ps", "-ww", "-t", ",".join(names),
                                    "-o", "pid=,ppid=,pgid=,tpgid=,tty=,stat=,args="], **OPTIONS)
    processes, jobs = {}, {}
    for row in rows.splitlines():
        fields = row.split(None, 6)
        if len(fields) != 7:
            continue
        pid, parent, group, foreground = map(int, fields[:4])
        tty, args = "/dev/" + fields[4], fields[6].split()
        processes[pid] = (tty, args)
        if group == foreground > 0 and fields[4] not in ("??", "?"):
            jobs.setdefault(tty, []).append((pid, parent, fields[5], args))
    programs = {}
    for tty, members in jobs.items():
        # The lowest process ID in the foreground job is its first process, usually the group leader.
        _, parent, stat, args = min(members)
        owner = processes.get(parent)
        # The terminal's own shell was started from outside the terminal, or by the login program iTerm runs.
        own_shell = owner is None or owner[0] != tty or program_name(owner[1][0]) == "login"
        if stat.startswith(("T", "Z")):
            continue
        if agent := next(filter(None, (own_status(member_args) for _, _, _, member_args in members)), None):
            programs[tty] = agent
        elif not at_prompt(args, own_shell):
            programs[tty] = program_name(args[0])
    return programs


class TerminalActivity:
    """Cache foreground programs briefly, so several phone polls in quick succession share one ps read."""

    # A read takes about 12 ms, so phone polls a third of a second apart each see fresh programs.
    FRESH_FOR = 0.3

    def __init__(self):
        self.lock = Lock()
        self.read_at = 0
        self.ttys = frozenset()
        self.programs = {}

    def snapshot(self, ttys):
        ttys = frozenset(ttys)
        with self.lock:
            now = time.monotonic()
            if now - self.read_at >= self.FRESH_FOR or not ttys <= self.ttys:
                self.ttys = ttys
                try:
                    self.programs = foreground_programs(ttys)
                except (OSError, ValueError, subprocess.SubprocessError):
                    self.programs = {}  # A failed read shows no status rather than a stale one.
                self.read_at = now
            return {tty: self.programs[tty] for tty in ttys if tty in self.programs}
