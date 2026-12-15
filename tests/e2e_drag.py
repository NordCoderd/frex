#!/usr/bin/env python3
"""End-to-end check of dragging a path out of the tree, in a real Rex.

Starts a background Rex session holding a tree and a shell to its right,
types mouse reports into the tree (the X10 encoding curses asks for), and
reads the shell's screen to see what was pasted. The session is removed at
the end. Needs a running Rex; prints SKIP without one.

It can't show what Rex itself sends for a real pointer drag (the encoding,
the clamping at the pane's edge): that needs a person with a mouse.

    python3 tests/e2e_drag.py
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.join(HERE, "..", "frex", "tree.py")
PRESS, MOVE, RELEASE = 0, 32, 3


def rex(*args: str) -> str:
    r = subprocess.run(["rex", *args], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise RuntimeError(f"rex {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def until(what: str, check: "callable", wait: float = 8) -> "object":
    end = time.time() + wait
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


class Rig:
    def __init__(self, repo: str):
        self.sid = None
        made = json.loads(rex("new", "frex-e2e", "--json", "--cwd", repo, "--shell", "none",
                              "--", sys.executable, TREE, repo))
        self.sid = made["session_id"]
        self.tree = made["initial_windows"][0]["block_ids"][0]
        made = json.loads(rex("split", "-s", self.sid, "-b", self.tree, "--split", "right",
                              "--ratio", "70", "--focus=false", "--json", "--shell", "none",
                              "--", "/bin/sh"))
        self.target = made["block_ids"][0]
        size = json.loads(rex("api", "call", "-s", self.sid, "com.superlogical.terminal.size",
                              json.dumps({"block_id": self.tree})))
        self.cols, self.lines = size["columns"], size["rows"]
        # X10 can't carry a column past 94 safely through `write` (bytes above 127).
        assert self.cols < 95, f"the tree pane is {self.cols} columns wide; X10 tops out at 94"

    def screen(self, block: str) -> "list[str]":
        return rex("capture", "-s", self.sid, "-b", block).splitlines()

    def row(self, name: str) -> int:
        return until(f"the tree to show {name}",
                     lambda: next((y for y, line in enumerate(self.screen(self.tree)) if name in line), None))

    def mouse(self, *events: "tuple[int, int, int]"):
        for b, x, y in events:
            data = "\x1b[M" + chr(32 + b) + chr(33 + x) + chr(33 + y)
            rex("block", "call", "-s", self.sid, "-b", self.tree, "write", json.dumps({"data": data}))
            time.sleep(0.08)

    def clear_target(self):
        rex("block", "call", "-s", self.sid, "-b", self.target, "write", json.dumps({"data": "\x15"}))
        time.sleep(0.2)

    def close(self):
        if self.sid:
            subprocess.run(["rex", "kill", self.sid], capture_output=True, timeout=10)


def main() -> int:
    if not shutil.which("rex"):
        print("SKIP: no rex")
        return 0
    repo = os.path.realpath(tempfile.mkdtemp(prefix="frex-e2e-"))
    for name in ("app.py", "my file.txt"):
        open(os.path.join(repo, name), "w").close()
    subprocess.run(["git", "init", "-q", repo], check=True)
    rig, failed = None, 0
    try:
        rig = Rig.__new__(Rig)  # so close() runs even if setting up fails half way
        rig.__init__(repo)
        edge = rig.cols - 1

        def case(name: str, events: list, pasted: "str | None", said: str):
            nonlocal failed
            rig.clear_target()
            y = rig.row(name)
            rig.mouse(*[(b, x, y if dy is None else dy) for b, x, dy in events])
            try:
                if pasted:
                    until(f"{pasted} in the shell", lambda: pasted in "".join(rig.screen(rig.target)))
                else:
                    time.sleep(1)
                    assert "frex-e2e" not in "".join(rig.screen(rig.target)), "something was pasted"
                if said:
                    until(f"'{said}' in the tree", lambda: any(said in line for line in rig.screen(rig.tree)))
                print("PASS", name, said or "(click)")
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
                print("  tree:  ", [line for line in rig.screen(rig.tree) if line.strip()][-1:])
                print("  shell: ", [line for line in rig.screen(rig.target) if line.strip()])

        app, spaced = os.path.join(repo, "app.py"), os.path.join(repo, "my file.txt")
        case("app.py", [(PRESS, 3, None), (MOVE, edge, None), (RELEASE, edge, None)],
             app + " ", "Pasted app.py")
        case("my file.txt", [(PRESS, 3, None), (MOVE, 8, None), (MOVE, edge, None), (RELEASE, edge, None)],
             shlex.quote(spaced), "Pasted my file.txt")
        case("app.py", [(PRESS, 3, None), (MOVE, edge, None), (MOVE, 5, None), (RELEASE, 5, None)],
             None, "Drop cancelled")
        case("app.py", [(PRESS, edge, None), (RELEASE, edge, None)], None, "")
    finally:
        if rig:
            rig.close()
        shutil.rmtree(repo, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
