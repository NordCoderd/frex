"""End-to-end drag check in a real Rex: types X10 mouse reports into a tree in a background
session and reads what the shell to its right got pasted. Prints SKIP without rex."""
import json, os, shlex, shutil, subprocess, sys, tempfile, time
TREE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frex", "tree.py")
PRESS, MOVE, RELEASE = 0, 32, 3

def rex(*args):
    r = subprocess.run(["rex", *args], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise RuntimeError(f"rex {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout

def until(what, check):
    end = time.time() + 8
    while time.time() < end:
        if got := check():
            return got
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")

def main():
    if not shutil.which("rex"):
        print("SKIP: no rex")
        return 0
    repo = os.path.realpath(tempfile.mkdtemp(prefix="frex-e2e-"))
    for name in ("app.py", "my file.txt"):
        open(os.path.join(repo, name), "w").close()
    subprocess.run(["git", "init", "-q", repo], check=True)
    sid, failed = None, 0
    try:
        made = json.loads(rex("new", "frex-e2e", "--json", "--cwd", repo, "--shell", "none", "--", sys.executable, TREE, repo))
        sid, tree = made["session_id"], made["initial_windows"][0]["block_ids"][0]
        shell = json.loads(rex("split", "-s", sid, "-b", tree, "--split", "right", "--ratio", "70", "--focus=false", "--json", "--shell", "none", "--", "/bin/sh"))["block_ids"][0]
        edge = json.loads(rex("api", "call", "-s", sid, "com.superlogical.terminal.size", json.dumps({"block_id": tree})))["columns"] - 1
        assert edge < 94, f"the tree pane is {edge + 1} columns wide; X10 tops out at 94"
        screen = lambda block: rex("capture", "-s", sid, "-b", block).splitlines()
        write = lambda block, data, pause: (rex("block", "call", "-s", sid, "-b", block, "write", json.dumps({"data": data})), time.sleep(pause))
        for name, events, pasted, said in [
            ("app.py", [(PRESS, 3), (MOVE, edge), (RELEASE, edge)], os.path.join(repo, "app.py") + " ", "Pasted app.py"),
            ("my file.txt", [(PRESS, 3), (MOVE, 8), (MOVE, edge), (RELEASE, edge)], shlex.quote(os.path.join(repo, "my file.txt")), "Pasted my file.txt"),
            ("app.py", [(PRESS, 3), (MOVE, edge), (MOVE, 5), (RELEASE, 5)], None, ""),
            ("app.py", [(PRESS, edge), (RELEASE, edge)], None, ""),
        ]:
            write(shell, "\x15", 0.2)  # Ctrl-U clears the shell's line
            y = until(f"the tree to show {name}", lambda: next((y for y, line in enumerate(screen(tree)) if name in line), None))
            for b, x in events:
                write(tree, "\x1b[M" + chr(32 + b) + chr(33 + x) + chr(33 + y), 0.08)
            try:
                if pasted:  # the shell wraps long paths, so look at its lines joined
                    until(f"{pasted} in the shell", lambda: pasted in "".join(screen(shell)))
                    until(f"'{said}' in the tree", lambda: said in "\n".join(screen(tree)))
                else:
                    time.sleep(1)
                    assert "frex-e2e" not in "".join(screen(shell)), "something was pasted"
                print("PASS", name, said or "(nothing pasted)")
            except AssertionError as e:
                failed += 1
                print(f"FAIL {name} {e}", f"  tree:   {[line for line in screen(tree) if line.strip()][-1:]}",
                      f"  shell:  {[line for line in screen(shell) if line.strip()]}", sep="\n")
    finally:
        if sid:
            subprocess.run(["rex", "kill", sid], capture_output=True, timeout=10)
        shutil.rmtree(repo, ignore_errors=True)
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
