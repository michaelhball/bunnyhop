"""Run the command-line tools the bridge uses: tmux, pbpaste, and open."""
import subprocess


def run(*args):
    """Run a command and return its output without the final newline. Raise ValueError when the command fails, takes
    longer than four seconds, or cannot start."""
    try:
        proc = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=4)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(str(exc)) from exc
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "Command failed")
    return proc.stdout.rstrip("\n")
