"""Headless tests for the tree's Go to File: the index and the fuzzy matcher.

Run from the checkout:  python3 -m unittest discover -s tests
"""
import importlib.util
import json
import os
import queue
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("tree", os.path.join(HERE, "..", "frex", "tree.py"))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)

FILES = [
    "kernel/src/main/java/org/school/kernel/domain/Day.java",
    "kernel/src/main/java/org/school/kernel/domain/Lesson.java",
    "kernel/src/main/java/org/school/kernel/planning/LessonEntity.java",
    "kernel/src/main/java/org/school/kernel/domain/Assignment.java",
    "notes/school-day-policies.md",
    "spec/01-kernel/rules.md",
    "spec/02-verification/rules.md",
    "pom.xml",
    "kernel/pom.xml",
]


def best(query, files=FILES):
    q, _ = t.parse_query(query)
    scored = [(m[0], p) for p in files for m in [t.fuzzy(q, p)] if m]
    return [p for _, p in sorted(scored, reverse=True)]


class Fuzzy(unittest.TestCase):
    def test_file_name_wins(self):
        self.assertEqual(best("day")[0], FILES[0])
        self.assertEqual(best("Lesson")[:2], [FILES[1], FILES[2]])
        self.assertEqual(best("pom")[0], "pom.xml")

    def test_scattered_letters_and_paths(self):
        self.assertEqual(best("kdomday"), [FILES[0]])
        self.assertEqual(best("02/rules")[0], "spec/02-verification/rules.md")
        self.assertEqual(best("AssJava")[0], FILES[3])

    def test_no_match(self):
        self.assertIsNone(t.fuzzy("zzz", "pom.xml"))

    def test_positions_mark_the_name(self):
        _, pos = t.fuzzy("day", FILES[0])
        self.assertEqual([FILES[0][p] for p in pos], ["D", "a", "y"])

    def test_line_suffix(self):
        self.assertEqual(t.parse_query("Day.java:42"), ("day.java", 42))
        self.assertEqual(t.parse_query(" Day "), ("day", None))


class Icons(unittest.TestCase):
    def test_types_and_names(self):
        icons = t.icons
        self.assertEqual(icons.icon_for("main.py"), icons.EXT[".py"])
        self.assertEqual(icons.icon_for("Dockerfile.dev"), icons.NAME["Dockerfile"])
        self.assertEqual(icons.icon_for("BUILD"), icons.EXT[".bazel"])
        self.assertEqual(icons.icon_for("whatever"), icons.DEFAULT)
        self.assertEqual(icons.icon_for("src", is_dir=True, is_open=True), icons.FOLDER_OPEN)

    def test_every_icon_is_one_cell(self):
        for glyph, rgb in list(t.icons.EXT.values()) + list(t.icons.NAME.values()):
            self.assertEqual(len(glyph), 1)
            self.assertEqual(len(rgb), 3)

    def test_256_colours(self):
        self.assertEqual(t.icons.xterm256((0, 0, 0)), 16)
        self.assertEqual(t.icons.xterm256((255, 255, 255)), 231)


class Settings(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        self.old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.dir

    def tearDown(self):
        if self.old is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self.old
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_round_trip(self):
        self.assertEqual(t.load_settings(), {})
        t.save_settings(show_ignored=False)
        t.save_settings(other=1)
        self.assertEqual(t.load_settings(), {"show_ignored": False, "other": 1})
        self.assertTrue(t.settings_path().startswith(self.dir))

    def test_broken_file_is_ignored(self):
        os.makedirs(os.path.dirname(t.settings_path()))
        with open(t.settings_path(), "w") as f:
            f.write("{not json")
        self.assertEqual(t.load_settings(), {})


class Keys(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        self.path = os.path.join(self.dir, "keys.conf")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def keymap(self, pane, text):
        with open(self.path, "w") as f:
            f.write(text)
        return t.keys.KeyMap(pane, self.path)

    def test_defaults_without_a_file(self):
        km = t.keys.KeyMap("tree", self.path)
        self.assertEqual((km.get("c"), km.get("b"), km.get("down"), km.errors), ("changes", "branch", "down", []))

    def test_override_steals_and_unbinds(self):
        km = self.keymap("tree", "[tree]\nchanges = x  # comment\nbranch = c\npreview = none\n")
        self.assertEqual((km.get("x"), km.get("c"), km.get("b"), km.get("p")), ("changes", "branch", None, None))
        self.assertNotIn("p", " ".join(k for k, _ in km.help()).split())

    def test_names_and_errors(self):
        km = self.keymap("tree", "[tree]\ndown = ctrl+N shift+j\nup = cmd+k\nnope = q\n")
        self.assertEqual((km.get("ctrl+n"), km.get("J")), ("down", "down"))
        self.assertEqual(len(km.errors), 2)  # cmd+ is viewer-only, and no action 'nope'
        km = self.keymap("viewer", "[viewer]\nclose = cmd+w\n")
        self.assertEqual((km.get("cmd+w"), km.get("x"), km.errors), ("close", None, []))

    def test_curses_names(self):
        self.assertEqual([t.key_name(k) for k in (10, 32, 16, ord("G"), t.curses.KEY_NPAGE)],
                         ["enter", "space", "ctrl+p", "G", "pgdn"])

    def test_template_parses_to_defaults(self):
        km = self.keymap("tree", "\n".join(l[2:] if l.startswith("# ") and "=" in l else l
                                           for l in t.keys.template().splitlines()))
        self.assertEqual(km.errors, [])
        self.assertEqual(km.get("c"), "changes")


@unittest.skipIf(shutil.which("git") is None, "needs git")
class BranchMode(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        d = self.dir

        def g(*args):
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=d,
                           check=True, capture_output=True)

        def write(rel, text, mode="w"):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(d, rel), mode) as f:
                f.write(text)

        g("init", "-q", "-b", "main")
        for rel in ("src/a.py", "src/old.py", "docs/keep.md"):
            write(rel, "x\n")
        g("add", ".")
        g("commit", "-qm", "init")
        g("checkout", "-q", "-b", "feature")
        write("src/new.py", "new\n")
        g("rm", "-q", "src/old.py")
        g("add", ".")
        g("commit", "-qm", "feature")
        g("checkout", "-q", "main")
        write("docs/keep.md", "main moves on\n", "a")
        g("commit", "-qam", "main")
        g("checkout", "-q", "feature")
        write("src/a.py", "wip\n", "a")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_pull_request_view(self):
        st = t.Status.load(self.dir, branch_mode=True)
        self.assertEqual(st.base, "main")
        self.assertEqual({p: xy for p, (_, xy) in st.files.items()},
                         {"src/a.py": "M ", "src/new.py": "A ", "src/old.py": "D "})
        self.assertEqual(set(t.Status.load(self.dir).files), {"src/a.py"})

    def test_line_counts(self):
        with open(os.path.join(self.dir, "src", "scratch.txt"), "w") as f:
            f.write("one\ntwo\nthree")  # untracked, no final newline
        with open(os.path.join(self.dir, "src", "blob.bin"), "wb") as f:
            f.write(b"\0\1\2")
        head = t.Status.load(self.dir)
        self.assertEqual(head.lines["src/a.py"], (1, 0))  # the uncommitted "wip"
        self.assertEqual(head.lines["src/scratch.txt"], (3, 0))
        self.assertIsNone(head.lines["src/blob.bin"])
        branch = t.Status.load(self.dir, branch_mode=True)
        self.assertEqual(branch.lines["src/new.py"], (1, 0))   # committed on the branch
        self.assertEqual(branch.lines["src/old.py"], (0, 1))
        sub = t.Status.load(os.path.join(self.dir, "src"), branch_mode=True)
        self.assertEqual(sub.lines["a.py"], (1, 0))

    def test_numstat_renames(self):
        subprocess.run(["git", "mv", "src/new.py", "src/newer.py"], cwd=self.dir, check=True)
        with open(os.path.join(self.dir, "src", "newer.py"), "a") as f:
            f.write("more\n")
        st = t.Status.load(self.dir, branch_mode=True)
        self.assertEqual(st.lines.get("src/newer.py"), (2, 0))

    def test_subfolder_paths(self):
        st = t.Status.load(os.path.join(self.dir, "src"), branch_mode=True)
        self.assertEqual(set(st.files), {"a.py", "new.py", "old.py"})

    def test_base_from_git_config(self):
        subprocess.run(["git", "config", "frex.base", "nope"], cwd=self.dir, check=True)
        st = t.Status.load(self.dir, branch_mode=True)
        self.assertIsNone(st.base)
        self.assertIn("frex.base", st.base_error)
        subprocess.run(["git", "config", "frex.base", "main"], cwd=self.dir, check=True)
        self.assertEqual(t.Status.load(self.dir, branch_mode=True).base, "main")


class Width(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        self.old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.dir
        self.pane = 0.5  # what the app laid out
        self.side = "left"

    def tearDown(self):
        if self.old is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self.old
        shutil.rmtree(self.dir, ignore_errors=True)

    def keeper(self, want, fixing=True):
        w = t.Width("block:x", want, fixing)
        w.rex = "rex"

        def call(ratio):
            if ratio > 0 and abs(self.pane - ratio) >= 0.01:
                self.pane = ratio
                return {"ratio": ratio, "side": self.side, "set": True}
            return {"ratio": self.pane, "side": self.side}
        w.call = call
        return w

    def test_sets_its_width_then_remembers_yours(self):
        w = self.keeper(0.25)
        w.tick()
        self.assertEqual(self.pane, 0.25)  # pulled back from the app's 50/50
        w.start = w.last_set = 0           # the layout has settled
        w.tick()
        self.assertFalse(w.fixing)
        self.pane = 0.33                   # you drag the divider
        w.resized()
        w.resized_at -= 1
        w.tick()
        self.assertEqual(t.load_settings()["tree_width"], 0.33)

    def test_moving_to_the_right_is_remembered_and_keeps_the_width(self):
        w = self.keeper(0.2, fixing=False)
        self.pane = 0.2
        w.tick()                           # baseline: left, 20%
        self.pane, self.side = 0.8, "right"  # Move Pane swaps, the split keeps its ratio
        w.next_check = 0
        w.tick()
        self.assertEqual(self.pane, 0.2)   # the tree keeps its own width
        settings = t.load_settings()
        self.assertEqual(settings["tree_side"], "right")
        self.assertNotEqual(settings.get("tree_width"), 0.8)
        self.side = "left"                 # and back
        w.next_check = 0
        w.tick()
        self.assertEqual(t.load_settings()["tree_side"], "left")

    def test_a_resize_while_starting_wins(self):
        w = self.keeper(0.178)
        w.tick()
        self.assertEqual(self.pane, 0.178)
        self.pane = 0.228                  # Cmd+Ctrl+Right right after opening
        w.next_check = 0
        w.tick()
        self.assertFalse(w.fixing)
        self.assertEqual((self.pane, t.load_settings()["tree_width"]), (0.228, 0.228))

    def test_the_apps_first_draw_is_undone(self):
        w = self.keeper(0.2)
        w.tick()
        self.pane = 0.5                    # the app draws the new split at 50/50
        w.next_check = 0
        w.tick()
        self.assertEqual(self.pane, 0.2)
        self.assertTrue(w.fixing)

    def test_rounding_never_keeps_it_fixing(self):
        w = self.keeper(0.178)
        w.tick()
        sets = []
        for k in range(8):                 # the app reports a rounded width
            self.pane = 0.169
            w.next_check = 0
            before = self.pane
            w.tick()
            sets.append(self.pane != before)
        self.assertEqual(sets, [False] * 8)  # no tug of war
        w.start -= 7
        w.tick()
        self.assertFalse(w.fixing)

    def test_after_a_restart_the_current_width_is_not_a_choice(self):
        self.pane = 0.2
        w = self.keeper(0.25, fixing=False)
        w.tick()
        self.assertEqual((self.pane, t.load_settings()), (0.2, {}))
        self.pane = 0.3
        w.next_check = 0
        w.tick()
        self.assertEqual(t.load_settings()["tree_width"], 0.3)


class Screen:
    """Just enough of a curses window to see what the tree draws."""

    def __init__(self, h, w):
        self.h, self.w, self.rows = h, w, [[" "] * w for _ in range(h)]

    def getmaxyx(self):
        return self.h, self.w

    def addnstr(self, y, x, text, n, attr=0):
        for i, c in enumerate(text[:n]):
            if x + i < self.w:
                self.rows[y][x + i] = c

    def text(self, y):
        return "".join(self.rows[y]).rstrip()


@unittest.skipIf(shutil.which("git") is None, "needs git")
class NarrowRows(unittest.TestCase):
    def test_long_name_stops_before_the_code(self):
        d = tempfile.mkdtemp(prefix="frex-test-")
        try:
            for name in ("WorkspaceRepositoryImplementation.java", "short.py"):
                open(os.path.join(d, name), "w").close()
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            app = t.App.__new__(t.App)
            app.scr, app.tree = Screen(6, 30), t.Tree(d)
            app.tree.status = t.Status.load(d)
            app.finder, app.rows, app.sel, app.top, app.attr = None, [], 0, 0, {}
            app.show_icons, app.line_counts, app.overlay, app.help = False, True, [], False
            app.sizes = t.BinarySizes()
            app.drag = types.SimpleNamespace(path=None)
            app.rebuild()
            app.draw_tree(30)
            self.assertEqual(app.scr.text(1), "   short.py                ??")
            self.assertEqual(app.scr.text(2), "   WorkspaceRepositoryImp… ??")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_row_being_dragged_is_painted(self):
        d = os.path.realpath(tempfile.mkdtemp(prefix="frex-test-"))  # as the tree sees it
        self.addCleanup(shutil.rmtree, d, True)
        for name in ("a.py", "b.py"):
            open(os.path.join(d, name), "w").close()
        app = t.App.__new__(t.App)
        app.scr, app.tree = Screen(6, 30), t.Tree(d)
        app.tree.status = t.Status()
        app.finder, app.rows, app.sel, app.top = None, [], 0, 0
        app.attr = {t.DRAGGED: 1 << 20}
        app.show_icons, app.line_counts, app.overlay, app.help = False, True, [], False
        app.sizes = t.BinarySizes()
        app.rebuild()
        app.drag = types.SimpleNamespace(path=os.path.join(d, "b.py"))   # held, not selected
        drawn = []
        app.put = lambda y, x, text, attr=0, width=None: drawn.append((y, text, attr))
        app.draw_tree(30)
        held = [(text, attr) for y, text, attr in drawn if y == 2]
        self.assertIn((" " * 30, 1 << 20), held)                       # the whole row is filled
        self.assertIn(("b.py", 1 << 20), held)
        self.assertFalse(any(attr & 1 << 20 for y, _, attr in drawn if y == 1))


@unittest.skipIf(shutil.which("git") is None, "needs git")
class BinarySize(unittest.TestCase):
    def test_binary_files_show_their_size(self):
        d = tempfile.mkdtemp(prefix="frex-test-")
        try:
            with open(os.path.join(d, "logo.png"), "wb") as f:
                f.write(b"\x89PNG\0" + bytes(4300))
            with open(os.path.join(d, "notes.txt"), "w") as f:
                f.write("text\n" * 900)
            open(os.path.join(d, "empty.bin"), "w").close()
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            app = t.App.__new__(t.App)
            app.scr, app.tree = Screen(6, 40), t.Tree(d)
            app.tree.status = t.Status.load(d)
            app.finder, app.rows, app.sel, app.top, app.attr = None, [], 0, 0, {}
            app.show_icons, app.line_counts, app.overlay, app.help = False, False, [], False
            app.sizes = t.BinarySizes()
            app.drag = types.SimpleNamespace(path=None)
            app.rebuild()
            app.draw_tree(40)
            rows = {app.scr.text(y).split()[0]: app.scr.text(y) for y in range(1, 4)}
            self.assertTrue(rows["logo.png"].endswith("4.2 KB ??"))
            self.assertNotIn("KB", rows["notes.txt"])   # text: no size
            self.assertNotIn(" B ", rows["empty.bin"])  # empty: nothing to say
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_human_size(self):
        self.assertEqual([t.human_size(n) for n in (512, 4300, 10240, 17 << 20)],
                         ["512 B", "4.2 KB", "10 KB", "17 MB"])


class DropFromFinder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        self.a = os.path.join(self.dir, "my logo.png")
        self.b = os.path.join(self.dir, "notes.txt")
        for p in (self.a, self.b):
            open(p, "w").close()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_one_path_as_rex_sends_it(self):
        self.assertEqual(t.parse_drop(self.b), [self.b])
        self.assertEqual(t.parse_drop(self.a), [self.a])          # a space, unescaped

    def test_several_files_however_they_come(self):
        escaped = self.a.replace(" ", "\\ ") + " " + self.b
        self.assertEqual(t.parse_drop(escaped), [self.a, self.b])  # shell escapes
        self.assertEqual(t.parse_drop(f"'{self.a}' '{self.b}'"), [self.a, self.b])
        self.assertEqual(t.parse_drop(self.a + "\n" + self.b), [self.a, self.b])
        self.assertEqual(t.parse_drop("file://" + self.a.replace(" ", "%20")), [self.a])

    def test_text_that_isnt_files(self):
        self.assertEqual(t.parse_drop("hello world"), [])
        self.assertEqual(t.parse_drop(self.b + " /no/such/file"), [])
        self.assertEqual(t.parse_drop("notes.txt"), [])           # relative: not a drop
        self.assertEqual(t.parse_drop(""), [])


class AfterSleep(unittest.TestCase):
    """Issue #6: after the Mac sleeps, accept() fails with ECONNABORTED."""

    def test_listener_survives_an_aborted_accept(self):
        import errno
        import queue
        import socket
        import threading
        real = socket.socket
        fails = [2]

        class Flaky(real):
            def accept(self):
                if fails[0]:
                    fails[0] -= 1
                    raise ConnectionAbortedError(errno.ECONNABORTED, "Software caused connection abort")
                return super().accept()

        d = tempfile.mkdtemp(prefix="frex-test-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "s")
        out = queue.Queue()
        t.socket.socket = Flaky
        try:
            threading.Thread(target=t.serve, args=(path, out), daemon=True).start()
            for _ in range(50):
                if os.path.exists(path):
                    break
                time.sleep(0.02)
        finally:
            t.socket.socket = real
        for msg in ({"op": "reveal", "path": "a"}, {"op": "reveal", "path": "b"}):
            c = real(socket.AF_UNIX, socket.SOCK_STREAM)
            c.connect(path)
            c.sendall((json.dumps(msg) + "\n").encode())
            c.close()
            self.assertEqual(out.get(timeout=3), msg)

    def test_thread_crash_goes_to_the_log_not_the_screen(self):
        import contextlib
        import io
        import threading
        import errlog
        d = tempfile.mkdtemp(prefix="frex-test-")
        self.addCleanup(shutil.rmtree, d, True)
        old_env, old_hook = os.environ.get("XDG_STATE_HOME"), threading.excepthook
        os.environ["XDG_STATE_HOME"] = d
        try:
            errlog.install("tree")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                th = threading.Thread(target=lambda: 1 / 0, name="serve")
                th.start()
                th.join()
            self.assertEqual(err.getvalue(), "")
            with open(errlog.log_path()) as f:
                text = f.read()
            self.assertIn("ZeroDivisionError", text)
            self.assertIn("tree, serve", text)
        finally:
            threading.excepthook = old_hook
            if old_env is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = old_env


class Reveal(unittest.TestCase):
    def test_reveal_opens_folders_and_selects(self):
        d = tempfile.mkdtemp(prefix="frex-test-")
        try:
            os.makedirs(os.path.join(d, "src", "app"))
            open(os.path.join(d, "src", "app", "main.py"), "w").close()
            open(os.path.join(d, "top.txt"), "w").close()
            app = t.App.__new__(t.App)  # no curses: just the tree logic
            app.tree, app.finder, app.rows, app.sel = t.Tree(d), None, [], 0
            app.rebuild()
            self.assertEqual([r.rel for r in app.rows], ["src", "top.txt"])
            app.reveal_path(os.path.join(d, "src", "app", "main.py"))
            self.assertEqual(app.current().rel, "src/app/main.py")
            app.reveal_path("/somewhere/else.py")  # outside the root: ignored
            self.assertEqual(app.current().rel, "src/app/main.py")
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Index(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="frex-test-")
        for rel in ("a/one.txt", "a/b/two.txt", "node_modules/x/skip.js", ".git/config", "ignored.log"):
            os.makedirs(os.path.dirname(os.path.join(self.dir, rel)) or self.dir, exist_ok=True)
            open(os.path.join(self.dir, rel), "w").close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_walk_outside_git(self):
        files = t.list_files(self.dir)
        self.assertIn("a/b/two.txt", files)
        self.assertNotIn("node_modules/x/skip.js", files)
        self.assertNotIn(".git/config", files)

    @unittest.skipIf(shutil.which("git") is None, "needs git")
    def test_git_view(self):
        shutil.rmtree(os.path.join(self.dir, ".git"))
        subprocess.run(["git", "init", "-q"], cwd=self.dir, check=True)
        with open(os.path.join(self.dir, ".gitignore"), "w") as f:
            f.write("*.log\nnode_modules/\n")
        files = t.list_files(self.dir)
        self.assertEqual(files, [".gitignore", "a/b/two.txt", "a/one.txt"])


class CopyPath(unittest.TestCase):
    """y copies the selection's absolute path."""

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="frex-test-"))  # as the tree sees it
        os.mkdir(os.path.join(self.d, "src"))
        open(os.path.join(self.d, "src", "app.py"), "w").close()
        self.app = t.App.__new__(t.App)
        self.app.tree = t.Tree(self.d)
        self.app.tree.expanded.add("src")
        self.app.finder, self.app.drop, self.app.ask = None, None, None
        self.app.rows, self.app.sel, self.app.top = [], 0, 0
        self.app.keys = t.keys.KeyMap("tree", os.path.join(self.d, "keys.conf"))  # none: the defaults
        self.app.rebuild()
        self.copied, self.written = [], []
        self.saved = t.clipboard.clipboard_set, t.sys.stdout
        t.clipboard.clipboard_set = self.copied.append
        t.sys.stdout = self

    def tearDown(self):
        t.clipboard.clipboard_set, t.sys.stdout = self.saved
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, s):
        self.written.append(s)

    def flush(self):
        pass

    def select(self, rel):
        self.app.sel = [r.rel for r in self.app.rows].index(rel)

    def test_y_copies_the_file(self):
        self.select("src/app.py")
        self.app.handle(ord("y"))
        path = os.path.join(self.d, "src", "app.py")
        self.assertEqual(self.copied, [path])
        self.assertIn(t.clipboard.osc52(path), self.written)
        self.assertEqual(self.app.msg, "Copied " + path)

    def test_y_copies_the_folder(self):
        self.select("src")
        self.app.handle(ord("y"))
        self.assertEqual(self.copied, [os.path.join(self.d, "src")])
# ---------------------------------------------------------------- dragging a path out

d = t.drag
SIDE = {"T": (0, 0, .25, 1), "A": (.25, 0, .75, 1)}
SIDE_VIEW = {"session_id": "s", "windows": [{"layers": [{"layout": {
    "rect": [0, 0, 1, 1], "split": {"direction": "horizontal", "ratio": .25,
                                    "before": {"rect": [0, 0, .25, 1], "block_id": "T"},
                                    "after": {"rect": [.25, 0, .75, 1], "block_id": "A"}}}}]}]}
GRID = {"T": (0, 0, .25, 1), "M1": (.25, 0, .4, .5), "M2": (.25, .5, .4, .5), "R": (.65, 0, .35, 1)}
STACK = {"P": (0, 0, 1, .333), "S": (0, .333, 1, .333), "F": (0, .667, 1, .334)}
RIGHT = {"A": (0, 0, .7, 1), "T": (.7, 0, .3, 1)}
UNDER = {"A": (0, 0, 1, .5), "T": (0, .5, 1, .5)}


def view_of(rects):
    """A session.view reply holding these panes, nested the way Rex nests splits."""
    leaves = [{"rect": list(r), "block_id": b} for b, r in rects.items()]
    node = leaves[0]
    for leaf in leaves[1:]:
        node = {"rect": [0, 0, 1, 1], "split": {"before": node, "after": leaf}}
    return {"session_id": "s", "windows": [{"layers": [{"layout": node}]}]}


def throwaway_state(test):
    """Point XDG_STATE_HOME at a temp dir for the test, so tracebacks land in a throwaway log."""
    state = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, state)
    test.addCleanup(os.environ.pop, "XDG_STATE_HOME", None)
    os.environ["XDG_STATE_HOME"] = state
    return state


class DropTarget(unittest.TestCase):
    def test_layout_rects_flattens_the_split_tree(self):
        self.assertEqual(d.layout_rects(SIDE_VIEW, "T"), SIDE)
        self.assertIsNone(d.layout_rects(SIDE_VIEW, "nope"))

    def test_every_side(self):
        self.assertEqual(d.drop_target(SIDE, "T", (19, 12), (20, 24), "right"), "A")
        self.assertEqual(d.drop_target(RIGHT, "T", (0, 10), (24, 24), "left"), "A")
        self.assertEqual(d.drop_target(STACK, "P", (30, 7), (80, 8), "bottom"), "S")   # F doesn't touch P
        self.assertEqual(d.drop_target(UNDER, "T", (30, 0), (80, 12), "top"), "A")

    def test_along_the_edge_picks_the_pane(self):
        self.assertEqual(d.drop_target(GRID, "T", (19, 3), (20, 24), "right"), "M1")
        self.assertEqual(d.drop_target(GRID, "T", (19, 20), (20, 24), "right"), "M2")

    def test_nothing_there(self):
        self.assertIsNone(d.drop_target(SIDE, "T", (0, 10), (20, 24), "left"))   # the window's edge
        self.assertIsNone(d.drop_target(SIDE, "T", (19, 10), (20, 24), None))


class FakeLink:
    """Stands in for RexLink: records focus calls and pastes, runs drops at once."""

    def __init__(self, rects, me="T", gate=None):
        self.rex, self.me = "rex", me
        self.rects, self.gate = rects, gate
        self.focused, self.pastes, self.said, self.jobs = [], [], [], []
        self.paste_ok, self.hold = True, False

    def view(self):
        if self.gate:
            self.gate.wait(2)
        return view_of(self.rects) if self.rects else None

    def focus(self, block):
        self.focused.append(block)

    focus_now = focus

    def paste(self, block, text):
        self.pastes.append((block, text))
        return self.paste_ok

    def drop(self, job):
        self.jobs.append(job)
        if not self.hold:
            self.run_jobs()

    def run_jobs(self):
        while self.jobs:
            self.said.append(self.jobs.pop(0)())


class DragStates(unittest.TestCase):
    def start(self, rects=SIDE, me="T", gate=None):
        self.link = FakeLink(rects, me, gate)
        self.g = d.Drag(self.link)
        return self.g, self.link

    def press(self, path, cell, size, wait=True):
        self.g.press(path, cell, size)
        if wait:
            self.assertTrue(self.g.ready.wait(2))

    def test_a_click_or_a_wiggle_inside_is_not_a_drag(self):
        g, link = self.start()
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((10, 9))
        g.release((10, 9))
        self.assertEqual((link.pastes, link.focused, link.said), ([], [], []))
        self.assertIsNone(g.path)

    def test_drag_out_focuses_and_pastes(self):
        g, link = self.start()
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9))
        self.assertEqual(link.focused, ["A"])
        g.release((19, 9))
        self.assertEqual(link.pastes, [("A", "/p/a.py ")])
        self.assertEqual(link.said, ["Pasted a.py into the next pane"])
        self.assertEqual(link.focused[-1], "A")

    def test_back_inside_then_release_does_nothing(self):   # Review Focus 1
        g, link = self.start()
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9)); g.motion((10, 9))
        self.assertEqual(link.focused, ["A", "T"])
        g.release((10, 9))
        self.assertEqual((link.pastes, link.said, link.focused), ([], [], ["A", "T"]))

    def test_corner_goes_to_the_side_reached_last(self):   # from M1: down into M2, then right into R
        g, link = self.start(GRID, me="M1")
        self.press("/p/a.py", (5, 5), (40, 12)); g.motion((20, 11))
        self.assertEqual(link.focused, ["M2"])
        g.motion((39, 11))
        self.assertEqual(link.focused, ["M2", "R"])
        g.release((39, 11))
        self.assertEqual(link.pastes, [("R", "/p/a.py ")])

    def test_a_corner_reached_in_one_move_takes_the_first_side(self):   # right before bottom
        g, link = self.start({"T": (0, 0, .25, .5), "B": (0, .5, .25, .5), "A": (.25, 0, .75, 1)})
        self.press("/p/a.py", (3, 5), (20, 12)); g.motion((19, 11))
        self.assertEqual(link.focused, ["A"])

    def test_a_dead_end_side_keeps_the_target(self):   # right into A, then down to the window's bottom row
        g, link = self.start()
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9)); g.motion((19, 23))
        self.assertEqual(link.focused, ["A"])
        g.release((19, 23))
        self.assertEqual(link.pastes, [("A", "/p/a.py ")])

    def test_a_click_at_the_trees_own_edge_stays_a_click(self):   # Review Focus 4: tree on the right
        for press, moves in (((0, 5), [(1, 5), (0, 5)]), ((1, 5), [(0, 5)])):
            g, link = self.start(RIGHT)
            self.press("/p/dir", press, (24, 24))
            for m in moves:
                g.motion(m)
            g.release(moves[-1])
            self.assertEqual((link.pastes, link.focused), ([], []))

    def test_a_press_near_the_edge_still_drags_once_it_moves(self):
        g, link = self.start()
        self.press("/p/a.py", (18, 9), (20, 24)); g.motion((19, 12))
        self.assertEqual(link.focused, ["A"])

    def test_layout_late_still_focuses_and_pastes(self):   # Review Focus 2
        gate = threading.Event()
        g, link = self.start(gate=gate)
        link.hold = True
        self.press("/p/a.py", (3, 9), (20, 24), wait=False); g.motion((19, 9))
        self.assertEqual(link.focused, [])
        g.release((19, 9))
        gate.set(); link.run_jobs()
        self.assertEqual(link.pastes, [("A", "/p/a.py ")])
        self.assertEqual(link.focused[-1], "A")

    def test_no_layout_at_all(self):   # Review Focus 5
        g, link = self.start(rects=None)
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9)); g.release((19, 9))
        self.assertEqual((link.said, link.pastes), (["Couldn't read the layout"], []))

    def test_path_is_shell_quoted(self):   # Review Focus 3
        g, link = self.start()
        self.press("/p/my file's $x.py", (3, 9), (20, 24)); g.motion((19, 9)); g.release((19, 9))
        self.assertEqual(link.pastes, [("A", shlex.quote("/p/my file's $x.py") + " ")])

    def test_failed_paste_says_so(self):   # Review Focus 5
        g, link = self.start()
        link.paste_ok = False
        self.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9)); g.release((19, 9))
        self.assertEqual(link.said, ["Couldn't paste into the next pane"])
        self.assertEqual(link.focused[-1], "T")

    def test_without_rex_nothing_starts(self):   # Review Focus 5
        g, link = self.start()
        link.rex = None
        g.press("/p/a.py", (3, 9), (20, 24)); g.motion((19, 9))
        self.assertIsNone(g.path)
        g.release((19, 9))
        self.assertEqual(link.focused, [])


class RexLinkCalls(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.answer = lambda args: subprocess.CompletedProcess(args, 0, '{"session_id": "s", "windows": []}', "")

        def run(args, **kw):
            self.calls.append((args, kw))
            return self.answer(args)
        self.addCleanup(setattr, t.drag.subprocess, "run", t.drag.subprocess.run)
        t.drag.subprocess.run = run

    def test_view_parses_and_survives_failure(self):
        link = d.RexLink("rex", "block:me")
        self.assertEqual(link.view()["session_id"], "s")
        self.assertEqual(self.calls[-1][0], ["rex", "api", "call", "-s", "block:me", "session.view", "{}"])
        self.answer = lambda args: subprocess.CompletedProcess(args, 1, "", "no")
        self.assertIsNone(link.view())

        def boom(args):
            raise subprocess.TimeoutExpired(args, 3)
        self.answer = boom
        self.assertIsNone(link.view())
        self.assertTrue(all(kw.get("timeout") == 3 for _, kw in self.calls))

    def test_paste_sends_a_paste_event(self):
        link = d.RexLink("rex", "block:me")
        self.assertTrue(link.paste("block:t", "/a/b.py "))
        args = self.calls[-1][0]
        self.assertEqual(args[:6], ["rex", "api", "call", "-s", "block:me", "block.event"])
        sent = json.loads(args[-1])
        self.assertEqual(sent["event"], {"type": "paste", "payload": {"text": "/a/b.py "}})
        self.assertEqual(sent["block_id"], "block:t")

    def test_failed_paste_is_false(self):   # Review Focus 5
        link = d.RexLink("rex", "block:me")
        self.answer = lambda args: subprocess.CompletedProcess(args, 1, "", "gone")
        self.assertFalse(link.paste("block:t", "x "))

        def boom(args):
            raise OSError("no rex")
        self.answer = boom
        self.assertFalse(link.paste("block:t", "x "))
        self.assertFalse(link.focus_now("block:t"))

    def test_worker_never_overlaps_newest_focus_wins_and_drops_survive(self):
        spans = []

        def slow(args):
            start = time.monotonic()
            time.sleep(.05)
            spans.append((start, time.monotonic(), args[-1]))
            return subprocess.CompletedProcess(args, 0, "", "")
        self.answer = slow
        link = d.RexLink("rex", "block:me")
        for b in "ABC":
            link.focus(b)
        link.drop(lambda: "done")
        self.assertEqual(link.messages.get(timeout=2), "done")
        done = [b for _, _, b in spans]
        self.assertEqual(done[-1], "C")
        self.assertNotIn("B", done)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))

    def test_a_failing_job_does_not_stop_the_worker(self):
        state = throwaway_state(self)
        link = d.RexLink("rex", "block:me")
        link.drop(lambda: 1 / 0)
        link.drop(lambda: "still here")
        self.assertEqual(link.messages.get(timeout=2), "still here")
        with open(os.path.join(state, "frex", "errors.log")) as f:
            self.assertIn("ZeroDivisionError", f.read())


class FakeDrag:
    """Records what the tree tells the drag."""

    def __init__(self):
        self.calls, self.path, self.fail = [], None, None
        self.link = types.SimpleNamespace(messages=queue.Queue())

    def press(self, path, cell, size):
        self.calls.append(("press", path, cell, size))
        self.path = path

    def motion(self, cell):
        self.calls.append(("motion", cell))

    def release(self, cell):
        self.calls.append(("release", cell))
        self.path = None
        if self.fail:
            raise self.fail


class DragFromTree(unittest.TestCase):
    def setUp(self):
        app = self.app = t.App.__new__(t.App)
        app.scr = Screen(24, 40)
        app.rows = [t.Row("/p/src", "src", 0, True), t.Row("/p/src/a.py", "src/a.py", 1, False)]
        app.top = app.sel = 0
        app.last_click, app.drop, app.preview, app.msg = (None, 0), None, False, ""
        app.drag = FakeDrag()
        app.opened, app.toggled = [], []
        app.activate = lambda row: app.opened.append(row.path)

        def toggle(row):   # like the real one: rebuilding replaces the rows
            app.toggled.append(row.path)
            app.rows = [t.Row("/p/other", "other", 0, False)] + app.rows
        app.toggle = toggle
        self.addCleanup(setattr, t.curses, "getmouse", t.curses.getmouse)

    def mouse(self, x, y, bstate):
        t.curses.getmouse = lambda: (0, x, y, 0, bstate)
        self.app.mouse()

    def test_press_motion_release_go_to_the_drag(self):
        self.mouse(10, 2, t.curses.BUTTON1_PRESSED)
        self.mouse(39, 2, t.curses.REPORT_MOUSE_POSITION)
        self.mouse(39, 2, t.curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.drag.calls, [("press", "/p/src/a.py", (10, 2), (40, 24)),
                                               ("motion", (39, 2)), ("release", (39, 2))])
        self.assertEqual(self.app.sel, 1)                      # the press still selects the row
        self.assertEqual(self.app.msg, "")                     # nothing to say about a drop

    def test_click_still_opens_on_double_click(self):
        for _ in range(2):
            self.mouse(10, 2, t.curses.BUTTON1_PRESSED)
            self.mouse(10, 2, t.curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.opened, ["/p/src/a.py"])

    def test_arrow_click_toggles_and_drags_the_row_it_was(self):
        self.mouse(0, 1, t.curses.BUTTON1_PRESSED)
        self.assertEqual(self.app.toggled, ["/p/src"])
        self.assertEqual(self.app.drag.calls[0][1], "/p/src")   # not the row toggle moved there

    def test_no_drag_while_a_finder_drop_waits(self):
        self.app.drop = {"paths": ["/x"], "aimed": True}
        self.app.copy_drop = lambda: None
        self.mouse(10, 2, t.curses.BUTTON1_PRESSED)
        self.assertEqual(self.app.drag.calls, [])

    def test_motion_without_a_drag_does_nothing(self):
        self.mouse(10, 2, t.curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.drag.calls, [])

    def test_messages_from_the_worker_are_shown(self):
        self.app.drag.link.messages.put("Pasted a.py into the next pane")
        self.app.show_drag_messages()
        self.assertEqual(self.app.msg, "Pasted a.py into the next pane")

    def test_failed_drag_call_never_raises(self):   # Review Focus 5
        throwaway_state(self)
        self.app.drag.fail = RuntimeError("rex went away")
        self.mouse(10, 2, t.curses.BUTTON1_PRESSED)
        self.mouse(39, 2, t.curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.msg, "Drag failed")


if __name__ == "__main__":
    unittest.main()
