# frex

An IntelliJ-style project tree, file viewer and editor for the [Rex](https://www.superlogical.com/rex) terminal.

## The idea

These days my terminal tabs mostly run coding agents. The agent does the work. My job is to keep up with it: what does the project look like, which files did it just touch, what exactly changed in them. For that I don't need an IDE. I need a quick look, without leaving the tab.

So that's frex. The agent runs in a Rex tab. When I want to check on it, **Cmd+Shift+E** opens the project tree beside it, in the same tab. Changed files stand out in their git colours, with `+/−` line counts. `b` narrows the tree to everything the branch has changed so far, the pull request before there's a pull request. If a file needs a closer look, it opens in a viewer pane next to the agent, as the file or as its diff. A line I really must fix, I fix right there. Then **Cmd+Shift+E** again, and the panel is gone. The agent never stopped, and I never left the tab.

frex doesn't turn the terminal into an IDE. It gives the terminal a window onto the project, open only while you look.

## How it looks

Press **Cmd+Shift+E** in a Rex terminal. A tree of the terminal's project opens on the left, coloured by git status the way IntelliJ colours it. Files open as tabs in a viewer pane in the same Rex tab, IntelliJ's editor area in miniature: syntax highlighting, change markers in the gutter, diffs, rendered Markdown, inline images. Press `e` and you're editing.

![frex in Rex: the git-coloured project tree on the left, a coding agent at work beside it, and Rex's frame around the focused pane](docs/screenshot.png)

![Reviewing an agent's work in one Rex tab: the tree in branch mode with +/− counts, the viewer showing app.js as a diff against main, and the agent still running below](docs/screenshot-agent.png)

![The tree in branch mode (b): only the files a pull request against main would contain, each with its +/− line count and git code, beside the agent that wrote them](docs/screenshot-branch.png)

It's a "plugin" in the only sense Rex has today: a Lua module for Rex's config plus two Python programs that run in panes. No dependencies beyond Python and git. Pygments, for highlighting, is optional and the installer sets it up.

## Install

You need Rex, `python3` (3.8 or newer) and `git`.

```sh
curl -fsSL https://raw.githubusercontent.com/antonarhipov/frex/main/install.sh | sh
```

Or clone it wherever you like and run the installer from there, which is the better choice if you want to hack on it:

```sh
git clone https://github.com/antonarhipov/frex.git && cd frex && ./install.sh
```

The installer is short; read it first if you like. It:

1. uses the checkout it runs from, or clones to `~/.local/share/frex` (set `FREX_HOME` to change that)
2. makes a venv in the checkout with Pygments (`FREX_NO_PYGMENTS=1` skips it)
3. writes `~/.config/rex/frex.lua`, a three-line loader pointing at the checkout
4. appends `require("frex").setup{}` to `~/.config/rex/init.lua` between `-- >>> frex` and `-- <<< frex` markers, once, after backing it up to `init.lua.bak-frex`
5. runs `rex config reload`

Run it again to update. `./uninstall.sh` removes the loader and the marked block. `./uninstall.sh --purge` also deletes `~/.local/share/frex` and the remembered settings in `~/.local/state/frex`.

## Configure

Options go in the `setup` call in `init.lua`. All of them are optional:

```lua
require("frex").setup{
  key = "cmd+shift+e",            -- open / focus / close the tree
  find_key = "cmd+shift+o",       -- Go to File, from any pane in the tab
  width = 0.25,                   -- share of the tab the first tree opens at
  narrower_key = "ctrl+cmd+left", -- resize the tree, `step` (0.05) per press,
  wider_key = "ctrl+cmd+right",   --   between min_width (0.10) and max_width (0.60)
  editor_keys = true,             -- pass Cmd+S, Cmd+Z, Shift+Cmd+Z to the editor
  icons = true,                   -- file type icons in the tree, finder and tabs
  external_editor = false,        -- e and Enter open your $EDITOR (see Editing)
}
```

**Width.** The tree opens at `width` the first time. Resize it, by dragging the divider or with the wider/narrower keys, and frex remembers: the next tree opens as wide as you left the last one. The width is kept in `~/.local/state/frex/settings.json`. Delete `tree_width` there to go back to `width`.

**Side.** The tree opens on the left. Move it to the right with Rex's Move Pane Right (⌥⇧⌘→) and the next tree opens on the right too, at the same width. Move it back to go back. The side is kept as `tree_side` in the same file.

Set any key to `false` to leave it unbound. The actions are also in the command palette ("Toggle File Tree", "Go to File", "File Tree: Wider", "File Tree: Narrower"), and you can run them with `rex do frex_tree`, `frex_find`, `frex_tree_wider` and `frex_tree_narrower`.

### Keys inside the tree and the viewer

Those are Rex shortcuts. The keys *inside* the panes (`j`, `c`, `d` and the rest) live in `~/.config/frex/keys.conf` (or `$XDG_CONFIG_HOME/frex/keys.conf`), one action per line, in a `[tree]` and a `[viewer]` section:

```ini
[tree]
changes = x            # one key
down = j down ctrl+n   # several, separated by spaces
preview = none         # unbound

[viewer]
close = x q cmd+w
```

A line replaces that action's default keys. Everything you don't mention keeps its defaults, and a key you give to one action is taken away from any other. Saved changes apply within a couple of seconds, no restart, and a mistake (an unknown action or key) shows up in the pane's status line. The `?` help and the tree's footer always show your current keys.

To start from a file that lists every action with its default keys, all commented out:

```sh
mkdir -p ~/.config/frex
python3 ~/.local/share/frex/frex/keys.py > ~/.config/frex/keys.conf   # or frex/keys.py in your checkout
```

Key names are a character (`a`, `G`, `/`, `?`), or `space`, `enter`, `tab`, `shift+tab`, `esc`, `backspace`, `delete`, `up`, `down`, `left`, `right`, `home`, `end`, `pgup`, `pgdn`, `f1`–`f12` and `ctrl+<letter>`. The viewer also takes `alt+<key>` and `cmd+<key>`. Text after `#` is a comment, so `#` itself can't be bound. A few keys stay fixed: the editing keys (they're the usual editor shortcuts), `1`–`9` for viewer tabs, and `ctrl+p` in the tree, which is what Cmd+Shift+O sends, unless you give it to another action.

## The tree

**Cmd+Shift+E** works like IntelliJ's Cmd+1. It opens the tree, focuses it if it's open elsewhere, and closes it if it's focused. The tree follows the directory of the terminal it was opened from. `cd` somewhere else and it re-roots at that git repository.

| Colour (Darcula) | Meaning |
| --- | --- |
| green | added (staged new file) |
| blue | modified, renamed, or a directory that contains changes |
| red | unversioned (new, not added to git) |
| grey | deleted, not yet committed (still shown in the tree) |
| magenta, bold | merge conflict |
| olive | ignored |

The git `XY` code is shown at the right edge too, so you don't depend on colour alone. Next to it, changed files show how many lines were added and removed, `+12 −3`, against HEAD, or against `main` in branch mode. Untracked files count all their lines as added, and binary files show none. The counts only appear where the name fits beside them, and `n` hides or shows them (remembered).

Files and folders get type icons, coloured by language, as in IntelliJ, and so do the finder results and the viewer's tabs. The icons are [Nerd Font](https://www.nerdfonts.com) glyphs. Rex draws them without a patched font, because Ghostty's core, which Rex uses, ships the symbols. In another terminal, or if you see empty boxes, install a Nerd Font or turn icons off with `icons = false` (or `FREX_ICONS=0`). File types live in `frex/icons.py`, and adding one is a single line.

| Key | Action |
| --- | --- |
| `j`/`k`, arrows, mouse | move, click again to open |
| drag a row out | paste its path into the pane past that edge (below) |
| `→`/`←` (`l`/`h`) | expand a folder or move down / collapse a folder or move up. Hold `→` to open the whole tree, hold `←` to fold it back, like IntelliJ |
| `/` | Go to File (below) |
| `Enter` | open the file in the viewer and focus it |
| `o` / `Space` | open the file in the viewer, stay in the tree |
| `d` | diff against HEAD in the viewer |
| `e` | edit the file in the viewer |
| `y` | copy the absolute path of the selected file or folder, like IntelliJ's Copy Absolute Path |
| `p` | inline preview, `v` switches content/diff, `J`/`K` scroll |
| `c` | changes only (like IntelliJ's Commit view) |
| `b` | compare with the base branch, `main`, instead of HEAD (below) |
| `i` | show / hide ignored files (remembered for the next tree) |
| `n` | show / hide the `+/−` line counts (remembered) |
| `f` | follow the terminal's directory on/off |
| `u` / `C` | move the root up / root at the selection |
| `r`, `?`, `q` | refresh, help, quit |

### Compare with main

`b` shows what a pull request from your branch would contain: every file that differs from where the branch left `main`, committed or not, plus untracked files. The colours and codes then describe the branch: `A` added, `M` modified, `D` deleted, `R` renamed. The header reads `vs main`, and changed files only are shown (`c` brings back the whole tree, still coloured against `main`). The viewer follows: `d` shows the file's diff against `main` (the status bar says `Diff vs main`), and the gutter marks, while viewing and while editing, mark the lines changed on the branch. So you can walk a PR file by file. The tree's inline preview diff (`p`, then `v`) does the same. Files already open in the viewer move along when you press `b`, and unsaved edits stay. `b` again goes back to comparing with HEAD, everywhere, and to the tree as it was: the whole tree, or changed files only if `c` was already on.

The comparison point is the merge-base, as on GitHub, so commits that land on `main` after you branched don't show up. The base is the remote's default branch (`origin/HEAD`), else `main` or `master`. For anything else, say a `develop` workflow, set it per repository:

```sh
git config frex.base develop
```

On `main` itself the view shows just your uncommitted work. With no shared history (a shallow clone, say) the tree says so and stays on HEAD.

### Dropping files from Finder

Drag files or folders from Finder onto the tree to copy them into the project. A terminal is told what was dropped, not where, so frex asks: the bottom line says `Copy logo.png to src/assets/`. The folder is the one under the pointer when you first move the mouse after letting go (within two seconds), else the selected one (or the selected file's). Pick another one by clicking it or moving with the usual keys, or press `/` to find a folder by name. `Enter`, or a double-click, copies; `Esc` cancels. Files are always copied, never moved. If a name is already taken, frex asks: `y` replace, `n` skip, `a` replace all, `Esc` stop. The copies show up as untracked, so git tells you what came in.

### Dragging a path to the next pane

Press a row and drag it out across the tree's edge, onto the agent's pane, say. The pane on the other side gets Rex's focus frame while you drag. Let go, and the file's absolute path is pasted there, quoted if it needs to be, and not sent: you finish the line. Rex tells a pane only where the pointer is inside it, so the tree goes by the edge you crossed and how far along it: around a corner, the edge you reached last wins, and only panes that touch the tree can be reached. To cancel, come back into the tree and let go. `Esc` goes to the pane that has focus, not to the tree.

## Go to File

**Cmd+Shift+O** from any pane in the tab, or `/` in the tree, opens a fuzzy finder over every file in the project, like IntelliJ's Go to File. It searches git's view of the project, tracked and untracked files but not ignored ones. Outside git it walks the directory and skips `node_modules`, `target`, `build` and the like. If the tab has no tree yet, one opens, already in the finder.

Type any letters of the path, in order. `day` finds `Day.java`, `kdomday` finds `kernel/…/domain/Day.java`, and `02/rules` finds `spec/02-verification/rules.md`. Matches in the file name, at word starts and in runs rank first, and shorter paths win ties. Before you type anything, changed files are listed first. Results show the file name in its git colour, then its folder, with the matched letters underlined.

| Key | Action |
| --- | --- |
| `↑`/`↓`, `⌃P`/`⌃N`, wheel | move |
| `Enter`, click | open in the viewer and show it in the tree |
| `Tab` | only show it in the tree |
| `⌃U`, `⌃W` | clear the query, delete a word |
| `Esc` | cancel |

Add `:42` to open at line 42: `Day.java:42`.

## The viewer

The viewer opens above your terminal and is drawn like an editor, not like a terminal: a tab strip, a breadcrumb status bar, a scrollbar. It follows the Rex theme, light or dark, live. Code is highlighted in IntelliJ Light or Darcula colours. The gutter marks lines added (green), modified (blue) or deleted (red) since HEAD. Diffs show changed lines on tinted backgrounds. Markdown is rendered with headings, lists, task boxes, quotes, tables, highlighted code blocks and clickable links. Images are drawn inline with the kitty graphics protocol. PNG works anywhere. Other formats are converted with `sips` or Quick Look on macOS, or ImageMagick elsewhere.

While the viewer has focus, the current line is highlighted, in view mode too, so you can tell at a glance where your keys will go. The highlight disappears when focus moves to another pane: Rex tells the viewer when it gains and loses focus. `j`/`k` move the line, and `e` starts editing right on it. Switching tabs in the viewer selects that file in the tree and opens its folders, like IntelliJ's "Always Select Opened File". The tree's filters stay as you set them.

**Tip: see which pane has focus.** With the tree, the viewer and an agent in one tab, it's easy to lose track of where your keys go. Rex can frame the focused pane: turn on **Highlight active pane edges** in Settings › Interface › Active Pane. Set **Animate active pane highlight** to *move*, and the frame slides to whichever pane you focus. **Inactive pane content opacity** dims the rest.

| Key | Action |
| --- | --- |
| `j`/`k` | move the highlighted line |
| `Space`/`b`, `g`/`G`, wheel | scroll |
| `←`/`→` | scroll sideways |
| `[`/`]`, `Tab`, `1`–`9`, click a tab | switch tabs (the tree follows) |
| `x`/`q`, click `×`, middle-click | close the tab |
| `d` | diff against HEAD |
| `m` | Markdown preview / source |
| `w` | soft-wrap long lines |
| `/`, `n`/`N` | find |
| `e`, `Enter`, click the text | edit the file right here (or in your `$EDITOR`, with `external_editor`) |
| `E` | edit in `$EDITOR` (`vi` if unset), then come back |
| `o` | open in the default app (`rex open`) |
| `Esc` | back to the file tree |
| `?` | key help |
| `Q` | close the viewer pane |

Open files reload when they change on disk.

## Editing

Press `e` or `Enter`, or click in the text, and the tab becomes an editor with a caret. Theme, highlighting and tabs stay the same. Gutter marks update as you type, worked out against HEAD in memory. `Esc` stops editing. For Markdown that takes you back to the rendered preview, if that's where you started. Unsaved tabs show `●` and keep your text until you save; `⌘S` works from the view too. Closing an unsaved tab, or the viewer, asks first.

| Key | Action |
| --- | --- |
| `⌘S` / `⌃S` | save |
| `⌘Z` / `⌃Z`, `⇧⌘Z` / `⌃Y` | undo, redo |
| `⌃C`, `⌃X`, `⌘V` / `⌃V` | copy, cut (the whole line if nothing is selected), paste |
| `⇧` + arrows, drag, double-click | select |
| `⌥←`/`⌥→`, `⌥⌫` | move or delete by word |
| `Home`/`End`, `⌃A`/`⌃E`, `⌃Home`/`⌃End` | line start (smart) and end, file start and end |
| `Tab`/`⇧Tab` | indent / outdent (the selected lines, too) |
| `⌃D` | duplicate the line or selection |
| `⌃/` | comment / uncomment |
| `⌥⇧↑`/`⌥⇧↓` | move lines |
| `⌃K`, `⌃U` | delete to line end / start |
| `⌃F`, `⌃G` / `⇧⌃G` | find, next, previous |
| `⌃PgUp`/`⌃PgDn` | switch tabs |
| `F1` | key help |

Enter keeps the indent and indents after `{`, `[`, `(` (and `:` in Python and YAML). Between a pair of brackets it opens a block. Backspace in leading spaces goes back one indent level. Tabs or spaces, the indent width, CRLF line endings and the final newline are detected and kept. Only UTF-8 text up to 2 MB is edited in place. Anything else goes to `E`.

If the file changes on disk while you edit, an unmodified buffer just reloads. A modified one keeps your text, and saving asks before overwriting.

**Why Cmd works in a terminal.** The viewer turns on the kitty keyboard protocol, so Rex sends it `⌘` combinations, and a plain `Esc`, as distinct sequences. frex binds `⌘S`, `⌘Z` and `⇧⌘Z` so they reach the viewer. In other panes those keys pass straight through. `⌘C` is deliberately not bound, so Rex's own copy keeps working everywhere. Copy from the editor with `⌃C`. It goes to the system clipboard (`pbcopy`, `wl-copy`, `xclip` or `xsel`) and, through OSC 52, to the clipboard of the machine you're sitting at, even when the Rex server is remote.

### Your own editor

`E` hands the current file to `$EDITOR` (`vi` if it isn't set) in the viewer pane. Quit the editor and you're back on the same tab, reloaded with your changes.

If that's how you always want to edit, turn it on for `e` and `Enter` too:

```lua
require("frex").setup{ external_editor = true }
```

Then `e`, `Enter`, and `e` in the tree open the file in your editor, at the line you're on. Quit and you're back where you were: same tab, same view, a diff still a diff, recomputed against what you saved. A click in the text only moves the highlight, so clicking into the pane doesn't throw you into vim.

The trade-off: while your editor runs, it has the whole pane. To look at another file, quit first, or use your editor's own way of opening files.

The editor is `$VISUAL` if set, else `$EDITOR`, the order git uses. With neither set, `external_editor` does nothing and you get the built-in editor. Rex starts frex with your login shell's environment, so export the variable in your shell profile (`~/.zshenv`, `~/.zprofile`), then reopen the viewer.

The line goes over as `+N` for vim, nvim, nano, emacs, micro and kakoune, `file:N` for helix, Sublime and Zed, and `-g file:N` for VS Code and Cursor. Other editors open at the top. A GUI editor needs its wait flag (`code --wait`), or frex comes back before you've edited anything. It reloads the file when it changes anyway.

## How it works

- `lua/frex.lua` defines the actions. It finds the focused terminal's cwd through the terminal block's `process` method, then splits a `Files` pane on the left of the tab.
- `frex/tree.py` is a curses TUI. It runs `git status --porcelain -z --ignored` every 2 seconds in a background thread. It follows the terminal by streaming `rex events --json` and reacting to `pwd_changed` and `process_changed`.
- `frex/viewer.py` draws with 24-bit colour, not curses, in a pane labelled `Viewer`. It listens on a Unix socket in `$TMPDIR` named after its own pane id. When you open a file, the tree looks for a `Viewer` pane in its own Rex tab and sends the file there. Only if there's none does it start one, above the terminal. So closing and reopening the tree keeps the same viewer and its tabs.
- Both programs reload themselves when their source file changes, keeping their state, unsaved edits included. Updating frex doesn't mean closing panes.
- Everything runs on the machine of the Rex server that owns the session, so it works against remote servers too.

## Development

Clone, run `./install.sh` from the clone, and edit in place. Open panes pick up Python changes by themselves. After changing `lua/frex.lua`, run `rex config reload`.

Tests are headless and use only the standard library. Pygments-dependent cases are skipped without it:

```sh
python3 -m unittest discover -s tests
```

Every function in `frex/` declares its parameter types, and its return type if it returns a value. The types come from the standard library and frex's own classes. [Ruff](https://docs.astral.sh/ruff/) checks that each type is written down; it doesn't check that the types are correct. The rules are in `ruff.toml`:

```sh
ruff check        # or, without installing it: uvx ruff check
```

Dragging a path out is checked end to end in a real Rex by `tests/e2e_drag.py`, which starts a background session, types mouse reports into a tree there, and reads what lands in the shell next to it:

```sh
python3 tests/e2e_drag.py
```

## Limitations

- Rex is in beta, and frex uses its newer APIs (`block.event`, `session.new_split`, `process_changed` events). It was built against the Rex release of December 2026. If something breaks after a Rex update, please open an issue.
- The editor is deliberately small: no completion, multiple carets, soft wrap or autosave.
- Inline images need a terminal that speaks the kitty graphics protocol. Rex does.

## License

[MIT](LICENSE)
