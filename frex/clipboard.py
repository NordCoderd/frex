"""Copy and paste. A copy also goes through the terminal (OSC 52): we run where Rex runs, maybe not on your machine."""
import base64
import shutil
import subprocess
COPY_CMDS = (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"])
PASTE_CMDS = (["pbpaste"], ["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "-ob"])

def osc52(text: str) -> str:
    return "\x1b]52;c;" + base64.b64encode(text.encode("utf-8")).decode() + "\x1b\\"

def run_first(cmds: tuple, **kw: object) -> bytes:
    try:  # the first of `cmds` that's installed, for up to 3 s: what it printed if captured, else b""
        return subprocess.run(next(c for c in cmds if shutil.which(c[0])), timeout=3, **kw).stdout or b""
    except (StopIteration, OSError, subprocess.TimeoutExpired):  # none is installed, or it failed
        return b""

def clipboard_set(text: str):  # to DEVNULL, never a pipe: xclip and wl-copy fork a child that would hold it for 3 s
    run_first(COPY_CMDS, input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def clipboard_get() -> str:
    return run_first(PASTE_CMDS, capture_output=True).decode("utf-8", "replace")
