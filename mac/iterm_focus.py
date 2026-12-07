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


class MissingTarget(ValueError):
    """A button's tab, window, or session no longer exists. The phone offers to pick its target again."""


# The scripts that read and control Mac apps. One worker loads them all.
APP_SCRIPTS = tuple(sorted(Path(__file__).with_name("apps").glob("*.js")))


class ScriptWorker:
    """Run JavaScript for Automation scripts in one osascript process that answers a JSON request per line."""

    def __init__(self, *scripts):
        self.scripts = scripts
        self.process = None
        self.lock = RLock()

    def start(self):
        if self.process is None or self.process.poll() is not None:
            self._stop()
            # osascript joins the -e arguments into one script, so each file sees the others' definitions.
            sources = [Path(script).read_text() for script in (*self.scripts, Path(__file__).with_name("serve.js"))]
            self.process = subprocess.Popen(
                ["osascript", "-l", "JavaScript", *(arg for source in sources for arg in ("-e", source))],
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
            raise (MissingTarget if result.get("missing") else ValueError)(result["error"])
        return result


class SessionStatus:
    """Keep iTerm's own status of the requested sessions fresh in the background while a phone asks for it, so tab
    buttons never wait for iTerm. Each read costs iTerm about 2 ms of work per session."""

    INTERVAL = 0.25
    # Phones ask several times a second while a page with tab buttons is open.
    WATCH_FOR = 3

    def __init__(self, script):
        self.worker = ScriptWorker(script)
        self.lock = Lock()
        self.watching = False
        self.asked_at = self.read_at = float("-inf")
        self.places = {}
        self.statuses = {}

    def snapshot(self, places):
        """Return the deck status of each requested session that iTerm reports a status for.

        places maps each session ID to the window ID and tab position where the session was last seen."""
        if not places:
            return {}
        with self.lock:
            self.places, self.asked_at = dict(places), time.monotonic()
            if not self.watching:
                self.watching = True
                Thread(target=self._watch, daemon=True).start()
            if self.asked_at - self.read_at > 4:
                return {}
            return {key: status for key, status in self.statuses.items() if key in places}

    def _watch(self):
        while True:
            with self.lock:
                if time.monotonic() - self.asked_at > self.WATCH_FOR:
                    self.watching = False
                    self.worker.close()
                    return
                places = self.places
            started = time.monotonic()
            statuses = self._read(places)
            with self.lock:
                self.statuses, self.read_at = statuses, time.monotonic()
            time.sleep(max(0, self.INTERVAL - (time.monotonic() - started)))

    def _read(self, places):
        request = {"op": "statuses", "places": [[key, *place] for key, place in sorted(places.items())]}
        try:
            found = self.worker.call(request, timeout=2).get("statuses")
        except ValueError:
            return {}  # iTerm is closed, slow, or older than its session status feature.
        if not isinstance(found, dict):
            return {}
        return {key: ITERM_STATUS[value] for key, value in found.items() if value in ITERM_STATUS}


class ItermFocus(ScriptWorker):
    def select(self, session, tab):
        return self.call([session, tab.get("windowId"), tab.get("tabIndex")])["tty"]
