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
from typing import Callable, Iterable, NamedTuple, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import errlog  # noqa: E402  (next to this file)

# The order sides are tried in when several are reached at once (a corner).
SIDES = ("right", "left", "bottom", "top")
# How far past an edge, as a fraction of the window, the point we look up lies.
# Rects are floats, so a neighbour's edge may not equal ours exactly.
NUDGE = 1e-4
# A side this many cells from the press doesn't count until the pointer has
# moved further than this from the press.
NEAR = 1
# How long a drop waits for the layout fetched at press.
LAYOUT_WAIT = 1.0
# No rex call may hold anything up for longer than this.
TIMEOUT = 3

Point = Tuple[float, float]


class Rect(NamedTuple):
    """A pane's place in the window, as fractions of the window."""

    x: float
    y: float
    w: float
    h: float

    def contains(self, point: Point) -> bool:
        px, py = point
        return self.x <= px < self.x + self.w and self.y <= py < self.y + self.h

    def cell_middle(self, cell: tuple, size: tuple) -> Point:
        """The middle of `cell` (x, y) in a pane of `size` (cols, lines) drawn in this rect."""
        (cx, cy), (cols, lines) = cell, size
        return (self.x + _middle(cx, cols) * self.w,
                self.y + _middle(cy, lines) * self.h)

    def just_past(self, side: str, point: Point) -> Point:
        """`point` moved to just outside this rect's `side`, keeping its place along that edge."""
        px, py = point
        if side == "right":
            return (self.x + self.w + NUDGE, py)
        if side == "left":
            return (self.x - NUDGE, py)
        if side == "bottom":
            return (px, self.y + self.h + NUDGE)
        return (px, self.y - NUDGE)


def _middle(index: int, count: int) -> float:
    """The middle of cell `index` of `count`, as a fraction of the whole."""
    return (index + .5) / max(count, 1)


def layout_rects(view: dict, me: str) -> "dict | None":
    """{block_id: Rect} for the layer of a session.view reply holding `me`."""
    for window in view.get("windows") or []:
        for layer in window.get("layers") or []:
            rects = _leaf_rects(layer.get("layout"))
            if me in rects:
                return rects
    return None


def _leaf_rects(layout: "dict | None") -> dict:
    """Every pane in a split tree, flattened to {block_id: Rect}."""
    rects = {}
    todo = [layout]
    while todo:
        node = todo.pop()
        if not isinstance(node, dict):
            continue
        if node.get("block_id"):
            rects[node["block_id"]] = Rect(*(node.get("rect") or (0, 0, 0, 0)))
        split = node.get("split") or {}
        todo += [split.get("before"), split.get("after")]
    return rects


def edges(cell: tuple, size: tuple, margin: int = 0) -> set:
    """The sides of a pane of `size` (cols, lines) that `cell` (x, y) lies on, or within `margin` of."""
    (x, y), (cols, lines) = cell, size
    last_col, last_line = cols - 1, lines - 1
    sides = set()
    if x <= margin:
        sides.add("left")
    if x >= last_col - margin:
        sides.add("right")
    if y <= margin:
        sides.add("top")
    if y >= last_line - margin:
        sides.add("bottom")
    return sides


def drop_target(rects: dict, me: str, cell: tuple, size: tuple, side: "str | None") -> "str | None":
    """The pane just past `side` of `me`, level with `cell`; None if there's none."""
    if side is None or me not in rects:
        return None
    mine = Rect(*rects[me])
    point = mine.just_past(side, mine.cell_middle(cell, size))
    for block, rect in rects.items():
        if block != me and Rect(*rect).contains(point):
            return block
    return None


def first_target(rects: dict, me: str, cell: tuple, size: tuple, sides: Iterable[str]) -> "str | None":
    """The pane past the first of `sides`, in SIDES order, that has one."""
    for side in SIDES:
        if side in sides:
            target = drop_target(rects, me, cell, size, side)
            if target:
                return target
    return None


class Layout:
    """The pane rects for one press, read from Rex on a thread."""

    def __init__(self):
        self.rects = None
        self.ready = threading.Event()  # set when the fetch is done

    @classmethod
    def fetch(cls, link: "object") -> "Layout":
        layout = cls()
        threading.Thread(target=layout._read, args=(link,), daemon=True).start()
        return layout

    def _read(self, link: "object"):
        view = link.view()
        self.rects = layout_rects(view, link.me) if view else None
        self.ready.set()


class Drag:
    """One drag at a time: press arms it, motion aims, release drops.

    Letting go with nowhere to drop (back inside the tree, or past an edge
    with no pane) does nothing: focus is already back on the tree.

    `link` talks to Rex (RexLink). Its focus() and drop() return at once, so
    the tree never waits on Rex; a drop's message comes back on link.messages.
    """

    def __init__(self, link: "object"):
        self.link = link
        self.path = None       # the pressed row's path while a drag is armed
        self.layout = Layout()  # each press fetches its own

    @property
    def ready(self) -> threading.Event:
        """Set once the layout fetched at the last press is in."""
        return self.layout.ready

    def press(self, path: str, cell: tuple, size: tuple):
        """Arm a drag of `path`, pressed at `cell` in a pane of `size`."""
        if not (self.link.rex and self.link.me):
            return  # outside Rex there's nowhere to drop
        self.path, self.start, self.size = path, cell, size
        self.been_out = False  # the pointer has been past an edge in this drag
        self.side = None       # the side reached last that has a pane past it
        self.focused = None    # the pane this drag last asked Rex to focus
        self.seen = set()      # the sides the pointer was on at the last motion
        # The tree's own edge cells look the same as "past it", so sides next
        # to the press wait until the pointer moves away.
        self.near = edges(cell, size, margin=NEAR)
        self.layout = Layout.fetch(self.link)

    def target(self, side: "str | None", cell: tuple) -> "str | None":
        rects = self.layout.rects
        return drop_target(rects, self.link.me, cell, self.size, side) if rects else None

    def open_side(self, side: str, cell: tuple) -> bool:
        """A pane lies past `side`, or the layout isn't in yet to say there's none."""
        return self.layout.rects is None or self.target(side, cell) is not None

    def first_open(self, sides: set, cell: tuple) -> "str | None":
        """The first of `sides`, in SIDES order, with a pane past it."""
        for side in SIDES:
            if side in sides and self.open_side(side, cell):
                return side
        return None

    def moved_away(self, cell: tuple) -> bool:
        (x, y), (sx, sy) = cell, self.start
        return abs(x - sx) > NEAR or abs(y - sy) > NEAR

    def motion(self, cell: tuple):
        """The pointer moved (clamped to the tree's pane) with the button held."""
        if self.path is None:
            return
        if self.moved_away(cell):
            self.near = set()
        reached = edges(cell, self.size) - self.near
        # A newly reached side becomes the last one, unless nothing is past it.
        # Two at once (a corner in one move) go by SIDES order, as everywhere else.
        newly = self.first_open(reached - self.seen, cell)
        if newly:
            self.side = newly
        elif self.side not in reached:
            self.side = self.first_open(reached, cell)
        self.seen = reached
        self.been_out = self.been_out or self.side is not None
        self.aim(cell)

    def aim(self, cell: tuple):
        """Focus the pane the pointer points at; back inside, that's the tree again."""
        if self.side:
            want = self.target(self.side, cell)
        elif self.been_out:
            want = self.link.me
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
            self.link.drop(partial(self.drop, path, cell, self.size, self.side, self.layout))

    def drop(self, path: str, cell: tuple, size: tuple, side: str, layout: Layout) -> "str | None":
        """Runs on the link's worker: focus the target and paste the path there."""
        link = self.link
        layout.ready.wait(LAYOUT_WAIT)
        rects = layout.rects
        if not rects:
            return "Couldn't read the layout"
        target = drop_target(rects, link.me, cell, size, side)
        if target is None:  # the side was picked before the layout came in
            target = first_target(rects, link.me, cell, size, edges(cell, size))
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

    def run(self, *args: str) -> "str | None":
        """Rex's output for `args`, or None if it failed or didn't answer."""
        try:
            # Output is captured: anything rex prints would land on the tree.
            done = subprocess.run([self.rex, *args], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    def api(self, method: str, params: str) -> "str | None":
        return self.run("api", "call", "-s", self.me, method, params)

    def view(self) -> "dict | None":
        """The session's layout (session.view), or None if Rex can't say."""
        out = self.api("session.view", "{}")
        if out is None:
            return None
        try:
            view = json.loads(out)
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
        return self.run("focus", block) is not None

    def paste(self, block: str, text: str) -> bool:
        """Paste `text` into `block` as if typed with bracketed paste; nothing is submitted."""
        event = {"block_id": block, "event": {"type": "paste", "payload": {"text": text}}}
        return self.api("block.event", json.dumps(event)) is not None

    def focus_queued(self) -> bool:
        """A focus request is waiting, so an older one would only be overridden."""
        with self.todo.mutex:
            return any(kind == "focus" for kind, _ in self.todo.queue)

    def work(self):
        while True:
            kind, arg = self.todo.get()
            try:
                if kind == "drop":
                    self.run_drop(arg)
                elif not self.focus_queued():
                    self.focus_now(arg)
            except Exception:
                errlog.log("tree, drag", traceback.format_exc())

    def run_drop(self, job: "Callable[[], str | None]"):
        message = job()
        if message:
            self.messages.put(message)
