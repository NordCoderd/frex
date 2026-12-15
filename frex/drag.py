"""Dragging a row out of the tree: the path lands in the pane past the edge.

Rex clamps a drag's motion and release to the pressed pane, so the edge the pointer
is pushed against, and where along it, picks the neighbouring pane on that side."""
import json
import os
import queue
import shlex
import subprocess
import sys
import threading
import traceback
from functools import partial
from types import SimpleNamespace
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import errlog  # noqa: E402  (next to this file)
SIDES = ("right", "left", "bottom", "top")  # tried in this order at a corner
NUDGE = 1e-4  # how far past an edge we look, as a fraction of the window: rects are floats
NEAR = 1  # clamping makes edge cells look "past it": sides this near the press wait for a move away
LAYOUT_WAIT = 1.0  # how long a drop waits for the layout fetched at press
TIMEOUT = 3  # no rex call may hold anything up for longer

def layout_rects(view: dict, me: str) -> "dict | None":
    """{block_id: (x, y, w, h)} for the layer of a session.view reply holding `me`."""
    for window in view.get("windows") or []:
        for layer in window.get("layers") or []:
            rects, todo = {}, [layer.get("layout")]
            while todo:
                node = todo.pop()
                if not isinstance(node, dict):
                    continue
                if node.get("block_id"):
                    rects[node["block_id"]] = tuple(node.get("rect") or (0, 0, 0, 0))
                todo += [(node.get("split") or {}).get(half) for half in ("before", "after")]
            if me in rects:
                return rects
    return None

def edges(cell: tuple, size: tuple, margin: int = 0) -> set:
    """The sides of a pane of `size` (cols, lines) that `cell` (x, y) lies on, or within `margin` of."""
    (x, y), (cols, lines) = cell, size
    hits = {"left": x <= margin, "right": x >= cols - 1 - margin,
            "top": y <= margin, "bottom": y >= lines - 1 - margin}
    return {side for side, hit in hits.items() if hit}

def drop_target(rects: dict, me: str, cell: tuple, size: tuple, side: "str | None") -> "str | None":
    """The pane just past `side` of `me`, level with `cell`; None if there's none."""
    if side is None or me not in rects:
        return None
    x, y, w, h = rects[me]
    (cx, cy), (cols, lines) = cell, size
    px, py = x + (cx + .5) / max(cols, 1) * w, y + (cy + .5) / max(lines, 1) * h
    px, py = {"right": (x + w + NUDGE, py), "left": (x - NUDGE, py),
              "bottom": (px, y + h + NUDGE), "top": (px, y - NUDGE)}[side]
    for block, (bx, by, bw, bh) in rects.items():
        if block != me and bx <= px < bx + bw and by <= py < by + bh:
            return block
    return None

class Drag:
    """One drag at a time: press arms it, motion aims, release hands the drop to `link`."""
    def __init__(self, link: "object"):
        self.link, self.path, self.layout = link, None, SimpleNamespace(rects=None, ready=threading.Event())
        self.ready = self.layout.ready  # set once the last press's layout is in

    def press(self, path: str, cell: tuple, size: tuple):
        if not (self.link.rex and self.link.me):
            return  # outside Rex there's nowhere to drop
        self.been_out, self.side, self.focused, self.seen = False, None, None, set()
        self.path, self.start, self.size, self.near = path, cell, size, edges(cell, size, margin=NEAR)
        layout = self.layout = SimpleNamespace(rects=None, ready=threading.Event())
        self.ready = layout.ready
        def read():  # on a thread: the tree never waits on Rex
            view = self.link.view()
            layout.rects = layout_rects(view, self.link.me) if view else None
            layout.ready.set()
        threading.Thread(target=read, daemon=True).start()

    def target(self, side: "str | None", cell: tuple) -> "str | None":
        rects = self.layout.rects
        return drop_target(rects, self.link.me, cell, self.size, side) if rects else None
    def first_open(self, sides: set, cell: tuple) -> "str | None":
        """The first of `sides` with a pane past it, or any if the layout isn't in yet."""
        return next((side for side in SIDES if side in sides and (
            self.layout.rects is None or self.target(side, cell) is not None)), None)

    def motion(self, cell: tuple):
        if self.path is None:
            return
        if max(abs(cell[0] - self.start[0]), abs(cell[1] - self.start[1])) > NEAR:
            self.near = set()
        reached = edges(cell, self.size) - self.near
        # A newly reached side wins; else keep the last one while it's still reached.
        self.side = self.first_open(reached - self.seen, cell) or (
            self.side if self.side in reached else self.first_open(reached, cell))
        self.seen = reached
        self.been_out = self.been_out or self.side is not None
        # Past an edge, focus the pane there; back inside after that, the tree again.
        want = self.target(self.side, cell) if self.side else self.been_out and self.link.me
        if want and want != self.focused:
            self.focused = want
            self.link.focus(want)

    def release(self, cell: tuple):
        if self.path is None:
            return
        self.motion(cell)
        path, self.path = self.path, None
        if self.side is not None:  # nowhere to drop: focus is already back on the tree
            self.link.drop(partial(self.drop, path, cell, self.size, self.side, self.layout))

    def drop(self, path: str, cell: tuple, size: tuple, side: str, layout: SimpleNamespace) -> "str | None":
        link = self.link  # runs on the link's worker
        layout.ready.wait(LAYOUT_WAIT)
        rects = layout.rects
        if not rects:
            return "Couldn't read the layout"
        # The side may have been picked before the layout came in.
        target = drop_target(rects, link.me, cell, size, side) or next((t for t in (
            drop_target(rects, link.me, cell, size, s) for s in SIDES if s in edges(cell, size)) if t), None)
        if target is not None:
            link.focus_now(target)
            if link.paste(target, shlex.quote(path) + " "):
                return f"Pasted {os.path.basename(path)} into the next pane"
        link.focus_now(link.me)
        return None if target is None else "Couldn't paste into the next pane"

class RexLink:
    """Rex calls for a drag. Focus and drops run in order on one worker; it never touches curses."""
    def __init__(self, rex: "str | None", me: "str | None"):
        self.rex, self.me, self.messages, self.todo = rex, me, queue.Queue(), queue.Queue()
        if rex and me:
            threading.Thread(target=self.work, name="drag", daemon=True).start()

    def run(self, *args: str) -> "str | None":
        try:  # output is captured: anything rex prints would land on the tree
            done = subprocess.run([self.rex, *args], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    def view(self) -> "dict | None":
        try:
            view = json.loads(self.run("api", "call", "-s", self.me, "session.view", "{}") or "null")
        except ValueError:
            return None
        return view if isinstance(view, dict) else None

    def focus(self, block: str):
        self.todo.put(("focus", block))
    def drop(self, job: "Callable[[], str | None]"):
        self.todo.put(("drop", job))
    def focus_now(self, block: str) -> bool:
        return self.run("focus", block) is not None

    def paste(self, block: str, text: str) -> bool:
        event = {"block_id": block, "event": {"type": "paste", "payload": {"text": text}}}
        return self.run("api", "call", "-s", self.me, "block.event", json.dumps(event)) is not None

    def work(self):
        while True:
            kind, arg = self.todo.get()
            try:
                if kind == "focus":
                    with self.todo.mutex:  # focus calls can finish out of order: a newer one supersedes
                        superseded = any(k == "focus" for k, _ in self.todo.queue)
                    if not superseded:
                        self.focus_now(arg)
                elif (message := arg()):
                    self.messages.put(message)
            except Exception:
                errlog.log("tree, drag", traceback.format_exc())
