"""Dragging a row out of the tree pastes its path into the pane past the edge it's pushed against."""
import contextlib, copy, errlog, json, os, queue, shlex, subprocess, threading, traceback  # errlog: next to this file
SIDES = {"right": (0, True), "left": (0, False), "bottom": (1, True), "top": (1, False)}  # (axis, far?), corner order
NUDGE, NEAR = 1e-4, 1  # how far past an edge to look, in window fractions; edges count further than this from the press
LAYOUT_WAIT, TIMEOUT = 1.0, 3  # seconds a drop waits for the layout fetched at press; no rex call may take longer
def panes(node: "object") -> dict:  # {block_id: (x, y, w, h)} for a session.view layout node and its splits
    if not isinstance(node, dict):
        return {}
    own = {node["block_id"]: tuple(node.get("rect") or (0, 0, 0, 0))} if node.get("block_id") else {}
    return {**own, **panes((node.get("split") or {}).get("before")), **panes((node.get("split") or {}).get("after"))}
def layout_rects(view: dict, me: str) -> "dict | None":  # panes() of the layer holding `me`
    layers = (panes(layer.get("layout")) for w in view.get("windows") or [] for layer in w.get("layers") or [])
    return next((rects for rects in layers if me in rects), None)
def edges(cell: tuple, size: tuple) -> set:  # the sides of a pane `size` big that `cell` lies on
    return {side for side, (i, far) in SIDES.items() if (cell[i] + 1 >= size[i] if far else cell[i] <= 0)}
def drop_target(rects: "dict | None", me: str, cell: tuple, size: tuple, side: "str | None") -> "str | None":
    if not (rects and side and me in rects):  # else the pane just past `side` of `me`, level with `cell`
        return None
    (i, far), r = SIDES[side], rects[me]  # r is (x, y, w, h): along axis i it starts at r[i] and spans r[i + 2]
    p = [r[j] + (cell[j] + .5) / max(size[j], 1) * r[j + 2] for j in (0, 1)]
    p[i] = r[i] + r[i + 2] + NUDGE if far else r[i] - NUDGE
    return next((b for b, (x, y, w, h) in rects.items() if b != me and x <= p[0] < x + w and y <= p[1] < y + h), None)
class Drag:  # one drag at a time: press arms it, motion aims, release hands the drop to `link`
    def __init__(self, link: "object"):
        self.link, self.path = link, None
    def press(self, path: str, cell: tuple, size: tuple):
        if self.link.rex and self.link.me:  # outside Rex there's nowhere to drop
            self.path, self.start, self.size, self.away, self.side, self.reached = path, cell, size, False, None, set()
            self.focused, self.ready, self.layout = self.link.me, threading.Event(), {}
            threading.Thread(target=self.read, args=(self.ready, self.layout), daemon=True).start()
    def read(self, ready: threading.Event, layout: dict):  # on a thread: the tree never waits on Rex
        layout["rects"] = layout_rects(self.link.view() or {}, self.link.me)
        ready.set()
    def target(self, side: "str | None") -> "str | None":
        return drop_target(self.layout.get("rects"), self.link.me, self.cell, self.size, side)
    def pick(self, sides: set) -> "str | None":  # the first with a pane past it; any, till the layout's in
        return next((s for s in SIDES if s in sides and (not self.layout.get("rects") or self.target(s))), None)
    def motion(self, cell: tuple):
        if self.path is not None:  # a newly reached side wins; else the last one, while it's still reached
            self.cell, self.away = cell, self.away or max(abs(a - b) for a, b in zip(cell, self.start)) > NEAR
            reached = edges(cell, self.size) if self.away else set()  # Rex clamps the pointer: edges near the press lie
            self.side = self.pick(reached - self.reached) or (self.side if self.side in reached else self.pick(reached))
            self.reached, want = reached, self.target(self.side) if self.side else self.link.me
            if want and want != self.focused:
                self.focused = want
                self.link.focus(want)
    def release(self, cell: tuple):
        self.motion(cell)
        if self.path and self.side:  # with nowhere to drop, focus is already back on the tree
            self.link.drop(copy.copy(self).drop)  # a copy: the next press may come before the drop runs
        self.path = None
    def drop(self) -> "str | None":  # on the link's worker; the side may predate the layout
        if not (self.ready.wait(LAYOUT_WAIT) and self.layout.get("rects")):
            return "Couldn't read the layout"
        if target := self.target(self.side) or self.target(self.pick(self.reached)):
            self.link.focus_now(target)
            if self.link.paste(target, shlex.quote(self.path) + " "):
                return f"Pasted {os.path.basename(self.path)} into the next pane"
        self.link.focus_now(self.link.me)
        return target and "Couldn't paste into the next pane"
def run(rex: str, *args: str, parse: "object" = str) -> "object":  # what rex prints, parsed; None if it fails
    with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):  # captured, or it'd land on the tree
        done = subprocess.run([rex, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        return parse(done.stdout) if done.returncode == 0 else None
class RexLink:  # Rex calls for a drag; focus and drops run in order on one worker, which never touches curses
    def __init__(self, rex: "str | None", me: "str | None"):
        self.rex, self.me, self.messages, self.todo, self.asks = rex, me, queue.Queue(), queue.Queue(), 0
        self.drop = self.todo.put  # a job for the worker; what it returns is said on the tree
        if rex and me:
            threading.Thread(target=self.work, name="drag", daemon=True).start()
    def view(self) -> "dict | None":
        view = run(self.rex, "api", "call", "-s", self.me, "session.view", "{}", parse=json.loads)
        return view if isinstance(view, dict) else None
    def paste(self, block: str, text: str) -> bool:
        event = {"block_id": block, "event": {"type": "paste", "payload": {"text": text}}}
        return run(self.rex, "api", "call", "-s", self.me, "block.event", json.dumps(event)) is not None
    def focus_now(self, block: str) -> bool:
        return run(self.rex, "focus", block) is not None
    def focus(self, block: str):  # focus calls can finish out of order: only the newest one is made
        self.asks += 1
        self.drop(lambda ask=self.asks: ask == self.asks and self.focus_now(block) and None)  # None: nothing to say
    def work(self):
        while True:
            try:
                if message := self.todo.get()():
                    self.messages.put(message)
            except Exception:
                errlog.log("tree, drag", traceback.format_exc())
