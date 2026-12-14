"""Key bindings for the tree and the viewer, and the keys.conf that changes them.

The file is ~/.config/frex/keys.conf ($XDG_CONFIG_HOME/frex/keys.conf):

    [tree]
    changes = x          # one key
    down = j down ctrl+n # several, separated by spaces
    preview = none       # unbound

A line replaces that action's default keys; anything not mentioned keeps its
defaults. A key given to one action is taken away from any other. Changes
apply within a couple of seconds, no restart. Run `python3 keys.py` for a
file listing every action with its defaults.

Text after # is a comment, so # itself can't be bound.
Key names: a character (a, G, /, ?), or space, enter, tab, shift+tab, esc,
backspace, delete, up, down, left, right, home, end, pgup, pgdn, f1-f12,
ctrl+<letter>. The viewer also takes alt+<key> and cmd+<key>.
"""
import configparser
import os
import sys
import time

# (action, default keys, what it does)
TREE = [
    ("down", "j down", "move down"),
    ("up", "k up", "move up"),
    ("page_down", "pgdn ctrl+d", "half a page down"),
    ("page_up", "pgup ctrl+u", "half a page up"),
    ("top", "g home", "first row"),
    ("bottom", "G end", "last row"),
    ("expand", "l right", "open folder, or move down"),
    ("collapse", "h left", "close folder, or move up"),
    ("open", "enter", "open in the viewer"),
    ("peek", "o space", "open in the viewer, stay here"),
    ("edit", "e", "edit in the viewer"),
    ("diff", "d", "diff in the viewer"),
    ("copy_path", "y", "copy the absolute path"),
    ("find", "/ ctrl+p", "go to file (name:42 for a line)"),
    ("changes", "c", "changed files only"),
    ("branch", "b", "compare with main / with HEAD"),
    ("ignored", "i", "show / hide ignored files"),
    ("line_counts", "n", "show / hide +/- line counts"),
    ("preview", "p", "inline preview"),
    ("preview_diff", "v", "preview: content / diff"),
    ("preview_down", "J", "scroll the preview down"),
    ("preview_up", "K", "scroll the preview up"),
    ("follow", "f", "follow the terminal's directory"),
    ("root_up", "u", "root one level up"),
    ("root_here", "C", "root at the selected folder"),
    ("refresh", "r", "refresh"),
    ("help", "?", "this help"),
    ("quit", "q", "close the tree"),
]

VIEWER = [
    ("down", "j down", "line down"),
    ("up", "k up", "line up"),
    ("page_down", "space f pgdn", "page down"),
    ("page_up", "b pgup", "page up"),
    ("half_down", "ctrl+d", "half a page down"),
    ("half_up", "ctrl+u", "half a page up"),
    ("top", "g home", "top"),
    ("bottom", "G end", "bottom"),
    ("scroll_right", "right", "scroll right"),
    ("scroll_left", "left", "scroll left"),
    ("next_tab", "] tab l ctrl+pgdn", "next tab (1-9 jump)"),
    ("prev_tab", "[ shift+tab h ctrl+pgup", "previous tab"),
    ("close", "x q", "close the tab"),
    ("diff", "d", "diff / file"),
    ("markdown", "m", "Markdown preview / source"),
    ("wrap", "w", "wrap long lines"),
    ("find", "/ ctrl+f cmd+f", "find"),
    ("find_next", "n", "next match"),
    ("find_prev", "N", "previous match"),
    ("edit", "e enter i", "edit here (esc stops), or in $EDITOR if opted in"),
    ("external_edit", "E", "edit in $EDITOR (vi if unset)"),
    ("open_app", "o", "open in the default app"),
    ("reload", "r", "reload"),
    ("back", "esc", "back to the file tree"),
    ("help", "? f1", "this help"),
    ("quit", "Q ctrl+c", "close the viewer"),
]

TABLES = {"tree": TREE, "viewer": VIEWER}
NAMED = {"space", "enter", "tab", "shift+tab", "esc", "backspace", "delete", "up", "down",
         "left", "right", "home", "end", "pgup", "pgdn"} | {f"f{n}" for n in range(1, 13)}
SHOW = {"up": "↑", "down": "↓", "left": "←", "right": "→", "space": "space"}


def config_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "frex", "keys.conf")


def normalize(name: str, pane: str) -> "str | None":
    """A key name as the config spells it -> canonical name, or None if invalid."""
    name = name.strip()
    if len(name) == 1:
        return name
    low = name.lower()
    if low in NAMED:
        return low
    mod, _, rest = low.rpartition("+")
    if mod == "shift" and len(rest) == 1 and rest.isalpha():
        return rest.upper()
    if mod == "ctrl" and len(rest) == 1 and (rest.isalpha() or rest in "/[]"):
        return f"ctrl+{rest}"
    if pane == "viewer" and mod in ("alt", "cmd", "shift+cmd", "ctrl", "alt+shift"):
        if len(rest) == 1 or rest in NAMED:
            return f"{mod}+{rest}"
    return None


class KeyMap:
    """key name -> action for one pane, defaults plus keys.conf."""

    def __init__(self, pane: str, path: "str | None" = None):
        self.pane = pane
        self.table = TABLES[pane]
        self.path = path or config_path()
        self.errors = []
        self.stamp = None
        self.checked = 0
        self.load()

    def load(self):
        keys = {action: default.split() for action, default, _ in self.table}
        self.errors = []
        user = {}
        cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#",),
                                       comment_prefixes=("#",))
        cp.optionxform = str  # keep action names as written
        try:
            self.stamp = os.stat(self.path).st_mtime_ns
            cp.read(self.path)
        except OSError:
            self.stamp = None
        except configparser.Error as e:
            self.errors.append(f"keys.conf: {str(e).splitlines()[0]}")
        if cp.has_section(self.pane):
            for action, value in cp.items(self.pane):
                if action not in keys:
                    self.errors.append(f"keys.conf [{self.pane}]: no action '{action}'")
                    continue
                names = []
                for word in value.split():
                    if word.lower() == "none":
                        continue
                    key = normalize(word, self.pane)
                    if key is None:
                        self.errors.append(f"keys.conf [{self.pane}] {action}: can't use '{word}'")
                    else:
                        names.append(key)
                user[action] = names
        # A key the user gave to one action is taken from every other action.
        taken = {k for names in user.values() for k in names}
        for action in keys:
            if action in user:
                keys[action] = user[action]
            else:
                keys[action] = [k for k in keys[action] if k not in taken]
        self.keys = keys
        self.action = {k: a for a, names in keys.items() for k in names}

    def changed(self) -> bool:
        """Reload if keys.conf changed; at most every 2 seconds. True if it did."""
        if time.time() - self.checked < 2:
            return False
        self.checked = time.time()
        try:
            stamp = os.stat(self.path).st_mtime_ns
        except OSError:
            stamp = None
        if stamp == self.stamp:
            return False
        self.load()
        return True

    def get(self, key: "str | None") -> "str | None":
        return self.action.get(key)

    def help(self) -> list:
        """[(keys as shown, description)] in table order, unbound actions left out."""
        rows = []
        for action, _, what in self.table:
            names = self.keys.get(action) or []
            if names:
                rows.append((" ".join(SHOW.get(k, k) for k in names), what))
        return rows


def template() -> str:
    """Every action with its defaults, commented out: a starting keys.conf."""
    out = ["# frex keys. Uncomment a line and change it; anything left as is keeps",
           "# its default. Several keys: separate them with spaces. none unbinds.",
           "# Key names: a, G, /, space, enter, tab, shift+tab, esc, backspace, delete,",
           "# up, down, left, right, home, end, pgup, pgdn, f1-f12, ctrl+x.",
           "# The viewer also takes alt+x and cmd+x.", ""]
    for pane, table in TABLES.items():
        out.append(f"[{pane}]")
        width = max(len(a) for a, _, _ in table)
        for action, default, what in table:
            out.append(f"# {action.ljust(width)} = {default.ljust(22)} # {what}")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    sys.stdout.write(template())
