"""Find the lines that changed in a git project."""
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 1_000_000
HUNK = re.compile(r"^@@ -\S+ \+(\d+)")
# Files that list dependencies; their old version is read too.
MANIFEST = re.compile(r"(?:^|/)(?:requirements[^/]*\.txt|package\.json|pyproject\.toml)$")


@dataclass
class ChangedFile:
    path: str
    added: list  # (line number, text) for every added line
    content: str  # the whole file after the change, or None if it was not read
    new: bool = False  # the change added this file
    size: int = 0  # bytes, filled in for added files
    old: str = None  # the text before the change, only read for dependency lists
    modules: frozenset = frozenset()  # names of the project's own Python modules


def git(root, *args):
    command = ["git", "-C", str(root), "-c", "core.quotepath=off", *args]
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout.decode("utf-8", "replace")


def parse_diff(diff):
    """Turn a unified diff into {path: [(line number, text), ...]}."""
    files, path, number, in_hunk = {}, None, 0, False
    for line in diff.split("\n"):
        line = line.rstrip("\r")
        if line.startswith("diff --git "):
            path, in_hunk = None, False
        elif not in_hunk and line.startswith("+++ "):
            name = line[4:].rstrip("\t")
            path = name[2:] if name.startswith("b/") else None
            if path:
                files[path] = []
        elif match := HUNK.match(line):
            number, in_hunk = int(match.group(1)), True
        elif in_hunk and path and line.startswith("+"):
            files[path].append((number, line[1:]))
            number += 1
    return files


def added_names(root, *command):
    """Return the paths that a git diff or show command reports as added."""
    output = git(root, *command, "--no-renames", "--diff-filter=A", "--name-only", "-z")
    return [name for name in output.split("\0") if name]


def committed_sizes(root):
    """Return {path: bytes} for every file in the last commit."""
    sizes = {}
    for entry in git(root, "ls-tree", "-r", "-l", "-z", "HEAD").split("\0"):
        if entry:
            details, path = entry.split("\t", 1)
            size = details.split()[-1]
            if size.isdigit():  # submodules show "-"
                sizes[path] = int(size)
    return sizes


def old_text(root, commit, path):
    """Return a file as it was in a commit, or None if it was not there."""
    try:
        return git(root, "show", f"{commit}:{path}")
    except RuntimeError:
        return None


def local_modules(root):
    """Return every name a Python file in the project could be imported by."""
    names = set()
    listing = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for path in listing.split("\0"):
        if path.endswith((".py", ".pyi", ".pyx")):
            parts = path.split("/")
            names.update(parts[:-1])
            names.add(parts[-1].split(".")[0])
    return frozenset(names)


def read_file(path):
    """Return the text of a small text file, or None."""
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        return None
    data = path.read_bytes()
    return None if b"\0" in data else data.decode("utf-8", "replace")


def collect(folder):
    """Return (description, changed files).

    Uncommitted work is checked first. If there is none, the last commit is.
    """
    root = Path(git(folder, "rev-parse", "--show-toplevel").strip())
    has_commit = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "-q", "HEAD"],
        capture_output=True,
    ).returncode == 0
    listing = ["ls-files", "-z", "--others", "--exclude-standard"]
    if not has_commit:
        listing.append("--cached")
    new = [name for name in git(root, *listing).split("\0") if name]
    diff = git(root, "diff", "--no-ext-diff", "-U0", "HEAD") if has_commit else ""

    files = []
    if diff or new:
        label = "uncommitted changes"
        fresh = set(new)
        if has_commit:
            fresh.update(added_names(root, "diff", "HEAD"))
        for path, added in parse_diff(diff).items():
            content = read_file(root / path)
            if content is not None:
                files.append(ChangedFile(path, added, content))
        for path in new:
            content = read_file(root / path)
            if content is not None:
                lines = list(enumerate(content.splitlines(), 1))
                files.append(ChangedFile(path, lines, content))
    else:
        label = "last commit"
        diff = git(root, "show", "--no-ext-diff", "--format=", "-U0", "HEAD")
        fresh = set(added_names(root, "show", "--format=", "HEAD"))
        for path, added in parse_diff(diff).items():
            content = git(root, "show", f"HEAD:{path}")
            if len(content) <= MAX_BYTES:
                files.append(ChangedFile(path, added, content))
    before = "HEAD~1" if label == "last commit" else "HEAD"
    modules = local_modules(root)
    for file in files:
        file.modules = modules
        file.new = file.path in fresh
        if not file.new and MANIFEST.search(file.path):
            file.old = old_text(root, before, file.path)
    # Added files with no readable lines (binary, empty or large) still count.
    for path in sorted(fresh - {file.path for file in files}):
        files.append(ChangedFile(path, [], None, new=True))
    sizes = committed_sizes(root) if label == "last commit" else None
    for file in files:
        if file.new and sizes is not None:
            file.size = sizes.get(file.path, 0)
        elif file.new and (root / file.path).is_file():
            file.size = (root / file.path).stat().st_size
    return label, files
