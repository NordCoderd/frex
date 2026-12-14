"""Copy and paste for the tree and the viewer.

They run where the Rex server runs, which may be another machine, so a copy
goes to that machine's clipboard and, through the terminal (OSC 52), to the
clipboard of the machine you're sitting at.
"""
import base64
import shutil
import subprocess

COPY_CMDS = (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"])
PASTE_CMDS = (["pbpaste"], ["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "-ob"])


def osc52(text: str) -> str:
    return "\x1b]52;c;" + base64.b64encode(text.encode("utf-8")).decode() + "\x1b\\"


def clipboard_set(text: str):
    for cmd in COPY_CMDS:
        if shutil.which(cmd[0]):
            try:
                # Not to the pane: an error (xclip without a display) would
                # land on the screen. Not captured either: xclip and wl-copy
                # leave a child serving the selection that holds a pipe open,
                # so run() would wait out the timeout.
                subprocess.run(cmd, input=text.encode("utf-8"), timeout=3,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            return


def clipboard_get() -> str:
    for cmd in PASTE_CMDS:
        if shutil.which(cmd[0]):
            try:
                out = subprocess.run(cmd, capture_output=True, timeout=3).stdout
                return out.decode("utf-8", "replace")
            except (OSError, subprocess.TimeoutExpired):
                return ""
    return ""
