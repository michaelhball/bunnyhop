"""Write a file so that a crash leaves either its old content or its new content, never part of it."""
import os
import tempfile


def atomic_write(path, data):
    """Replace the file at path with data: write a temporary file beside it, flush it to disk, then rename it."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
