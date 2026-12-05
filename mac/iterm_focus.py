"""Keep the macOS automation interpreter warm between tab selections."""
import json
from pathlib import Path
import select
import subprocess
from threading import RLock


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


class ItermFocus(ScriptWorker):
    def select(self, session, tab):
        return self.call([session, tab.get("windowId"), tab.get("tabIndex")])["tty"]
