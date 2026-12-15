"""Dragging a row out of the tree: the path lands in the pane past the edge.

Rex sends a drag's motion and release only to the pane the press was in, and
clamps their coordinates to that pane's edges. So the tree can't see which
pane the pointer is over. It can see which of its own edges the pointer was
pushed against, and where along it, and that picks the neighbouring pane on
that side. Around a corner the side reached last wins. A pane that doesn't
touch the tree can't be reached.

Clamping also makes the tree's own last column or row look the same as
"past it". So a side the press was next to doesn't count until the pointer
has moved away from the press: a click on a folder arrow at the edge stays a
click.
"""
import json
import os
import queue
import shlex
import subprocess
import sys
import threading
import traceback
from functools import partial
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import errlog  # noqa: E402  (next to this file)

# The order sides are tried in when several are reached at once (a corner).
SIDES = ("right", "left", "bottom", "top")
# How far past an edge, as a fraction of the window, the point we look up lies.
NUDGE = 1e-4
# How long a drop waits for the layout fetched at press.
LAYOUT_WAIT = 1.0
# No rex call may hold anything up for longer than this.
TIMEOUT = 3


def layout_rects(view: dict, me: str) -> "dict | None":
    """{block_id: (x, y, w, h)} for the layer of a session.view reply holding `me`."""
    for window in view.get("windows") or []:
        for layer in window.get("layers") or []:
            rects = {}
            todo = [layer.get("layout")]
            while todo:
                node = todo.pop()
                if not isinstance(node, dict):
                    continue
                if node.get("block_id"):
                    rects[node["block_id"]] = tuple(node.get("rect") or (0, 0, 0, 0))
                split = node.get("split") or {}
                todo += [split.get("before"), split.get("after")]
            if me in rects:
                return rects
    return None


def edges(cell: tuple, size: tuple) -> set:
    """The sides of a pane of `size` (cols, lines) that `cell` (x, y) lies on."""
    (x, y), (cols, lines) = cell, size
    return {side for side, on in (("left", x <= 0), ("right", x >= cols - 1),
                                  ("top", y <= 0), ("bottom", y >= lines - 1)) if on}


def drop_target(rects: dict, me: str, cell: tuple, size: tuple, side: "str | None") -> "str | None":
    """The pane just past `side` of `me`, level with `cell`; None if there's none."""
    if side is None or me not in rects:
        return None
    x0, y0, w, h = rects[me]
    (cx, cy), (cols, lines) = cell, size
    px = x0 + (cx + .5) / max(cols, 1) * w
    py = y0 + (cy + .5) / max(lines, 1) * h
    if side == "right":
        px = x0 + w + NUDGE
    elif side == "left":
        px = x0 - NUDGE
    elif side == "bottom":
        py = y0 + h + NUDGE
    else:
        py = y0 - NUDGE
    for block, (bx, by, bw, bh) in rects.items():
        if block != me and bx <= px < bx + bw and by <= py < by + bh:
            return block
    return None


class Drag:
    """One drag at a time: press arms it, motion aims, release drops.

    Letting go with nowhere to drop (back inside the tree, or past an edge
    with no pane) does nothing: focus is already back on the tree.

    `link` talks to Rex (RexLink). Its focus() and drop() return at once, so
    the tree never waits on Rex; a drop's message comes back on link.messages.
    """

    def __init__(self, link: "object"):
        self.link = link
        self.path = None     # the pressed row's path while a drag is armed
        self.left = False    # the pointer has been past an edge in this drag
        self.side = None     # the side reached last that has a pane past it
        self.ready = threading.Event()  # set when the layout fetch is done

    def press(self, path: str, cell: tuple, size: tuple):
        """Arm a drag of `path`, pressed at `cell` in a pane of `size`."""
        if not (self.link.rex and self.link.me):
            return  # outside Rex there's nowhere to drop
        self.path, self.start, self.size = path, cell, size
        self.left, self.side, self.focused = False, None, None
        self.seen = set()
        # Sides within a cell of the press count only once the pointer moves away.
        x, y = cell
        self.near = edges(cell, size) | edges((x - 1, y - 1), size) | edges((x + 1, y + 1), size)
        self.got, self.ready = {}, threading.Event()
        threading.Thread(target=self.fetch, args=(self.got, self.ready), daemon=True).start()

    def fetch(self, got: dict, ready: threading.Event):
        """Read the layout on a thread; a newer press has its own `got`."""
        view = self.link.view()
        got["rects"] = layout_rects(view, self.link.me) if view else None
        ready.set()

    def target(self, side: "str | None", cell: tuple) -> "str | None":
        rects = self.got.get("rects")
        return drop_target(rects, self.link.me, cell, self.size, side) if rects else None

    def open_side(self, side: str, cell: tuple) -> bool:
        """A pane lies past `side`, or the layout isn't in yet to say there's none."""
        return self.got.get("rects") is None or self.target(side, cell) is not None

    def motion(self, cell: tuple):
        """The pointer moved (clamped to the tree's pane) with the button held."""
        if self.path is None:
            return
        x, y = cell
        if self.near and (abs(x - self.start[0]) > 1 or abs(y - self.start[1]) > 1):
            self.near = set()
        now = edges(cell, self.size) - self.near
        # A newly reached side becomes the last one, unless nothing is past it.
        # Two at once (a corner in one move) go by SIDES order, as everywhere else.
        self.side = next((s for s in SIDES if s in now - self.seen and self.open_side(s, cell)), self.side)
        if self.side not in now:
            self.side = next((s for s in SIDES if s in now and self.open_side(s, cell)), None)
        self.seen = now
        self.left = self.left or self.side is not None
        if self.side:
            want = self.target(self.side, cell)
        elif self.left:
            want = self.link.me  # back inside after being out: focus returns to the tree
        else:
            want = None
        if want and want != self.focused:
            self.focused = want
            self.link.focus(want)

    def release(self, cell: tuple):
        """Let go: hand the drop to the link's worker, if there's somewhere to drop."""
        if self.path is None:
            return
        self.motion(cell)
        path, self.path = self.path, None
        if self.side is not None:
            self.link.drop(partial(self.drop, path, cell, self.size, self.side, self.got, self.ready))

    def drop(self, path: str, cell: tuple, size: tuple, side: str, got: dict,
             ready: threading.Event) -> "str | None":
        """Runs on the link's worker: focus the target and paste the path there."""
        link = self.link
        ready.wait(LAYOUT_WAIT)
        rects = got.get("rects")
        if not rects:
            return "Couldn't read the layout"
        target = drop_target(rects, link.me, cell, size, side)
        if target is None:  # the side was picked before the layout came in
            target = next(filter(None, (drop_target(rects, link.me, cell, size, s)
                                        for s in SIDES if s in edges(cell, size))), None)
        if target is None:
            link.focus_now(link.me)
            return None
        link.focus_now(target)
        if link.paste(target, shlex.quote(path) + " "):
            return f"Pasted {os.path.basename(path)} into the next pane"
        link.focus_now(link.me)
        return "Couldn't paste into the next pane"


class RexLink:
    """The tree's calls to Rex for a drag: layout, focus and paste.

    Focus and drops run one at a time on a worker thread: two `rex focus`
    calls in flight at once can finish in either order (seen in testing),
    leaving the frame on a pane the pointer has already left. A focus
    request that a newer one has superseded is skipped. A drop's message
    goes on `messages`, which the tree's main loop shows; the worker never
    touches curses.
    """

    def __init__(self, rex: "str | None", me: "str | None"):
        self.rex, self.me = rex, me
        self.messages = queue.Queue()
        self.todo = queue.Queue()
        if rex and me:
            threading.Thread(target=self.work, name="drag", daemon=True).start()

    def run(self, *args: str) -> "subprocess.CompletedProcess | None":
        try:
            # Output is captured: anything rex prints would land on the tree.
            return subprocess.run([self.rex, *args], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def view(self) -> "dict | None":
        """The session's layout (session.view), or None if Rex can't say."""
        r = self.run("api", "call", "-s", self.me, "session.view", "{}")
        try:
            view = json.loads(r.stdout) if r and r.returncode == 0 else None
        except ValueError:
            return None
        return view if isinstance(view, dict) else None

    def focus(self, block: str):
        """Move Rex's focus to `block` soon; returns at once."""
        self.todo.put(("focus", block))

    def drop(self, job: "Callable[[], str | None]"):
        """Run `job` on the worker after what's queued; its message, if any, goes on `messages`."""
        self.todo.put(("drop", job))

    def focus_now(self, block: str) -> bool:
        r = self.run("focus", block)
        return bool(r and r.returncode == 0)

    def paste(self, block: str, text: str) -> bool:
        """Paste `text` into `block` as if typed with bracketed paste; nothing is submitted."""
        event = {"block_id": block, "event": {"type": "paste", "payload": {"text": text}}}
        r = self.run("api", "call", "-s", self.me, "block.event", json.dumps(event))
        return bool(r and r.returncode == 0)

    def work(self):
        while True:
            kind, arg = self.todo.get()
            try:
                if kind == "drop":
                    msg = arg()
                    if msg:
                        self.messages.put(msg)
                else:
                    with self.todo.mutex:
                        newer = any(k == "focus" for k, _ in self.todo.queue)
                    if not newer:
                        self.focus_now(arg)
            except Exception:
                errlog.log("tree, drag", traceback.format_exc())
