"""Saves a file in one step, so stopping the program halfway never leaves a broken one."""
import os
import time


def save(path, content, private=False):
    """`content` is text or bytes. Creates the file's folder if it isn't there.

    On Linux and Mac, other users of the computer can't read a private file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # the page and the command line can run at once
    if private:
        temporary.touch(0o600)
    temporary.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    for wait in (0.05, 0.2, 1, None):
        try:
            temporary.replace(path)
            return
        except PermissionError:  # on Windows, a page that's reading the old file blocks this for a moment
            if wait is None:
                raise
            time.sleep(wait)
