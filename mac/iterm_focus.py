"""Keep the macOS automation interpreter warm between tab selections."""
import json
from pathlib import Path
import select
import subprocess
import time
from threading import Lock, RLock, Thread

# iTerm's session status, as the deck shows it. "background" means the agent's turn ended while work it started
# still runs. "done" and "error" stay until someone looks at the session.
ITERM_STATUS = {"working": "busy", "background": "busy", "waiting": "waiting", "error": "waiting",
                "done": "idle", "idle": "idle"}


class ScriptWorker:
    def __init__(self, script):
        self.script = script
        self.process = None
        self.lock = RLock()

    def start(self):
        if self.process is None or self.process.poll() is not None:
            self._stop()
            self.process = subprocess.Popen(
                ["osascript", "-l", "JavaScript", "-e", Path(self.script).read_text(),
                 "-e", Path(__file__).with_name("serve.js").read_text()],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
            )

    def close(self):
        with self.lock:
            self._stop()

    def _stop(self):
        if self.process:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
            if self.process.poll() is None:
                self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
            self.process = None

    def try_call(self, request):
        # A focus poll can skip a sample while this worker is sending a hop.
        if not self.lock.acquire(blocking=False):
            return None
        try:
            return self.call(request)
        finally:
            self.lock.release()

    def call(self, request, timeout=4):
        with self.lock:
            try:
                self.start()
                self.process.stdin.write(json.dumps(request) + "\n")
                self.process.stdin.flush()
                if not select.select([self.process.stdout], [], [], timeout)[0]:
                    raise OSError("Mac app did not respond. Check permissions on the Mac.")
                result = json.loads(self.process.stdout.readline())
            except (OSError, ValueError) as exc:
                self._stop()
                raise ValueError(f"Mac automation unavailable: {exc}") from exc
        if "error" in result:
            raise ValueError(result["error"])
        return result


class SessionStatus:
    """Read iTerm's own status of the requested sessions in the background, at most once a second, so tab buttons
    never wait for iTerm."""

    def __init__(self, script):
        self.worker = ScriptWorker(script)
        self.lock = Lock()
        self.reading = False
        self.read_at = float("-inf")
        self.ids = frozenset()
        self.statuses = {}

    def snapshot(self, ids):
        """Return the deck status of each requested session that iTerm reports a status for."""
        ids = frozenset(ids)
        if not ids:
            return {}
        with self.lock:
            age = time.monotonic() - self.read_at
            if not self.reading and (age >= 1 or not ids <= self.ids):
                self.reading = True
                Thread(target=self._read, args=(ids,), daemon=True).start()
            if age > 4:
                return {}
            return {key: status for key, status in self.statuses.items() if key in ids}

    def _read(self, ids):
        statuses = {}
        try:
            found = self.worker.call({"op": "statuses", "ids": sorted(ids)}, timeout=2).get("statuses")
            if isinstance(found, dict):
                statuses = {key: ITERM_STATUS[value] for key, value in found.items() if value in ITERM_STATUS}
        except ValueError:
            pass  # iTerm is closed, slow, or older than its session status feature.
        finally:
            with self.lock:
                self.statuses, self.ids = statuses, ids
                self.read_at = time.monotonic()
                self.reading = False


class ItermFocus(ScriptWorker):
    def select(self, session, tab):
        return self.call([session, tab.get("windowId"), tab.get("tabIndex")])["tty"]
