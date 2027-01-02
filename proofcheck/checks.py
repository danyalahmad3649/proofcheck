"""The checks. Each one looks at ChangedFile objects and yields Finding objects."""
import ast
import importlib.util
import json
import re
import sys
import warnings
from dataclasses import dataclass

try:
    import tomllib
except ImportError:  # Python 3.10 has no TOML reader
    tomllib = None


@dataclass
class Finding:
    level: str  # "high" or "medium"
    check: str
    path: str
    line: int
    message: str


SECRETS = [
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{40,})")),
    ("Slack token", re.compile(r"\b(?:xox[abeoprs]|xapp)-[0-9A-Za-z-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])")),
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("hard-coded password or key", re.compile(
        r"(?i)(?:password|passwd|secret|api_?key|token)\w*[\"']?\s*[:=]\s*"
        r"[\"'][^\"'\s]{8,}[\"']")),
]

LEFTOVERS = [
    ((".py",), "Python debugger call", re.compile(r"^\s*(?:breakpoint\(\)|(?:import pdb;\s*)?pdb\.set_trace\(\))")),
    ((".js", ".jsx", ".ts", ".tsx"), "debugger statement", re.compile(r"^\s*debugger\s*;?\s*$")),
    ((".js", ".jsx", ".ts", ".tsx"), "console.log left in", re.compile(r"^\s*console\.log\(")),
]

# skipIf and skipif are left alone: they only skip where a test cannot run.
SKIPPED_TESTS = [
    ((".py",), re.compile(r"^\s*@(?:unittest\.skip|(?:pytest\.)?mark\.(?:skip|xfail))\b")),
    ((".js", ".jsx", ".ts", ".tsx"), re.compile(
        r"^\s*(?:(?:it|test|describe)\.skip|x(?:it|test|describe))\s*\(")),
]

CONFLICT = re.compile(r"^(?:<{7}|>{7})(?: |$)")
NOTE = re.compile(r"\b(?:TODO|FIXME)\b")


def secrets(file):
    for number, text in file.added:
        for name, pattern in SECRETS:
            if pattern.search(text):
                # The value itself is never repeated in the report.
                yield Finding("high", "Secrets", file.path, number, f"Possible {name}")
                break


def leftovers(file):
    for number, text in file.added:
        if CONFLICT.match(text):
            yield Finding("high", "Leftovers", file.path, number, "Merge conflict marker")
        if note := NOTE.search(text):
            yield Finding("medium", "Leftovers", file.path, number, f"{note.group()} left in")
        for endings, name, pattern in LEFTOVERS:
            if file.path.endswith(endings) and pattern.search(text):
                yield Finding("medium", "Leftovers", file.path, number, name)


# A home folder only exists on one computer. Web addresses such as site.com/home/ are not paths.
LOCAL_PATH = re.compile(r"(?<![\w.~-])/(?:home|Users)/[\w.-]+/"
                        r"|\b[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)[\w.-]+")
DOC_ENDINGS = (".md", ".rst")


def local_paths(file):
    if file.path.lower().endswith(DOC_ENDINGS):
        return
    for number, text in file.added:
        if LOCAL_PATH.search(text):
            yield Finding("medium", "Leftovers", file.path, number,
                          "Path into one person's home folder; it will not exist elsewhere")


LOCALHOST = re.compile(r"\b(?:https?|wss?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])"
                       r"(?![\w-]|\.\w)", re.IGNORECASE)


def localhost_urls(file):
    # Tests and documents point at this computer on purpose.
    if file.path.lower().endswith(DOC_ENDINGS) or TEST_PATH.search(file.path):
        return
    for number, text in file.added:
        if not text.lstrip().startswith(("#", "//")) and LOCALHOST.search(text):
            yield Finding("medium", "Leftovers", file.path, number,
                          "localhost address only works on your own computer")


def skipped_tests(file):
    for endings, pattern in SKIPPED_TESTS:
        if file.path.endswith(endings):
            for number, text in file.added:
                if pattern.search(text):
                    yield Finding("medium", "Tests", file.path, number, "Test skipped or disabled")


CODE_ENDINGS = (".py", ".js", ".jsx", ".ts", ".tsx", ".go")
TEST_PATH = re.compile(r"(?:^|/)(?:tests?|__tests__)/|(?:^|/)test_[^/]*\.py$"
                       r"|_test\.(?:py|go)$|\.(?:test|spec)\.[jt]sx?$")
UNTESTED_LINES = 10  # smaller changes are let through


def missing_tests(files):
    if any(TEST_PATH.search(file.path) for file in files):
        return
    changed = [(file.path, number) for file in files if file.path.endswith(CODE_ENDINGS)
               for number, text in file.added
               if text.strip() and not text.lstrip().startswith(("#", "//"))]
    if len(changed) >= UNTESTED_LINES:
        path, line = changed[0]
        yield Finding("medium", "Tests", path, line,
                      f"{len(changed)} new lines of code, but no test file changed")


def tests(files):
    for file in files:
        yield from skipped_tests(file)
    yield from missing_tests(files)


def python_syntax(file):
    if not file.path.endswith(".py") or file.content is None:
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(file.content.lstrip("\ufeff"), file.path, "exec")
    except (SyntaxError, ValueError) as error:
        yield Finding("high", "Syntax", file.path, getattr(error, "lineno", None) or 1,
                      f"Python cannot read this file: {getattr(error, 'msg', error)}")


def allows_comments(path):
    """Some tools read .json files that hold comments, which json cannot parse."""
    folders, _, name = f"/{path.lower()}".rpartition("/")
    return name.startswith(("tsconfig", "jsconfig", "devcontainer")) or "/.vscode" in folders


def json_syntax(file):
    if not file.path.lower().endswith(".json") or file.content is None:
        return
    if allows_comments(file.path):
        return
    try:
        json.loads(file.content.lstrip("\ufeff"))
    except (ValueError, RecursionError) as error:
        # The parser's message names a position, never the file's contents.
        yield Finding("high", "Syntax", file.path, getattr(error, "lineno", 1),
                      f"JSON cannot be read: {getattr(error, 'msg', 'nested too deeply')}")


def toml_syntax(file):
    if tomllib is None or not file.path.lower().endswith(".toml") or file.content is None:
        return
    try:
        tomllib.loads(file.content.lstrip("\ufeff"))
    except (ValueError, RecursionError) as error:
        # Only the line number is kept: the parser's message can quote the file.
        found = re.search(r"at line (\d+)", str(error))
        number = int(found.group(1)) if found else max(1, len(file.content.splitlines()))
        yield Finding("high", "Syntax", file.path, number, "TOML cannot be read")


def syntax(file):
    yield from python_syntax(file)
    yield from json_syntax(file)
    yield from toml_syntax(file)


ENV_EXAMPLES = (".example", ".sample", ".template", ".dist")
LARGE_BYTES = 1_000_000


def added_files(file):
    if not file.new:
        return
    name = file.path.rsplit("/", 1)[-1].lower()
    is_env = name == ".env" or name.startswith(".env.") or name.endswith(".env")
    if is_env and not name.endswith(ENV_EXAMPLES):
        yield Finding("medium", "Files", file.path, 1,
                      "Environment file added; these often hold secrets")
    if file.size > LARGE_BYTES:
        yield Finding("medium", "Files", file.path, 1,
                      f"Large file added ({file.size / 1_000_000:.1f} MB)")


REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?=$|[\[<>=!~;@(#])")
PACKAGE_JSON_KEYS = ("dependencies", "devDependencies", "optionalDependencies",
                     "peerDependencies")


def python_names(lines):
    """Return {name: version part} for requirement lines such as "requests>=2"."""
    found = (REQUIREMENT.match(line) for line in lines if isinstance(line, str))
    return {re.sub(r"[-_.]+", "-", match.group(1)).lower(): match.string[match.end():]
            for match in found if match}


def no_version(spec):
    """Say whether a dependency was listed without any version."""
    if not isinstance(spec, str):
        return False
    spec = re.split(r"\s#|;|\s--", spec)[0].strip()
    spec = re.sub(r"^\[[^\]]*\]", "", spec).strip()  # extras such as [socks]
    return spec.lower() in ("", "*", "x", "latest")


def dependencies(path, text):
    """Return {name: version} from a dependency file, or None if it cannot be read."""
    name = path.rsplit("/", 1)[-1]
    text = text.lstrip("\ufeff")
    try:
        if name.startswith("requirements") and name.endswith(".txt"):
            return python_names(text.splitlines())
        if name == "package.json":
            data = json.loads(text)
            return {package: version for key in PACKAGE_JSON_KEYS
                    for package, version in data.get(key, {}).items()}
        if name == "pyproject.toml" and tomllib:
            project = tomllib.loads(text).get("project", {})
            lines = list(project.get("dependencies", []))
            for group in project.get("optional-dependencies", {}).values():
                lines += group
            return python_names(lines)
    except (ValueError, TypeError, AttributeError, RecursionError):
        pass  # the syntax check reports broken files
    return None


def new_dependencies(file):
    if file.content is None or (file.old is None and not file.new):
        return
    now = dependencies(file.path, file.content)
    before = {} if file.new else dependencies(file.path, file.old)
    if now is None or before is None:
        return
    for name in sorted(now.keys() - before.keys()):
        # Point at the added line that names it ("_", "-" and "." are the same).
        spelling = re.compile("[-_.]+".join(map(re.escape, name.split("-"))), re.IGNORECASE)
        line = next((number for number, text in file.added if spelling.search(text)), 1)
        yield Finding("medium", "Dependencies", file.path, line, f"New dependency: {name}")
        if no_version(now[name]):
            yield Finding("medium", "Dependencies", file.path, line,
                          f"{name} has no version, so any release can be installed; pin it")


def parse_python(file):
    """Return the syntax tree of a Python file, or None if it cannot be read."""
    if not file.path.endswith(".py") or file.content is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(file.content.lstrip("\ufeff"))
    except (SyntaxError, ValueError, RecursionError):
        return None  # the syntax check reports this


SUBPROCESS_CALLS = ("run", "call", "check_call", "check_output", "Popen")


def call_name(node):
    """Return the last part of the called name: "run" for subprocess.run(...)."""
    return getattr(node.func, "attr", getattr(node.func, "id", None))


def keyword_is(node, name, value):
    """Return the line of a name=value argument in a call, or None."""
    for keyword in node.keywords:
        if (keyword.arg == name and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is value):
            return keyword.value.lineno
    return None


HTTP_CALLS = ("get", "post", "put", "patch", "delete", "head", "options", "request",
              "stream", "Client", "AsyncClient")
TLS_OFF = "TLS certificate checking is turned off"
TLS_PATTERNS = [
    ((".js", ".jsx", ".ts", ".tsx"), re.compile(
        r"\brejectUnauthorized\s*:\s*false\b|\bNODE_TLS_REJECT_UNAUTHORIZED\s*=\s*[\"']?0")),
    ((".go",), re.compile(r"\bInsecureSkipVerify\s*[:=]\s*true\b")),
]


def tls_off_line(node):
    """Return the line where a Python node turns off certificate checks, or None."""
    if isinstance(node, ast.Call) and call_name(node) in HTTP_CALLS:
        return keyword_is(node, "verify", False)
    if isinstance(node, ast.Attribute) and node.attr == "_create_unverified_context":
        return node.lineno
    if isinstance(node, ast.Assign):
        names = {getattr(target, "attr", None) for target in node.targets}
        value = node.value
        if ("verify_mode" in names and getattr(value, "attr", None) == "CERT_NONE"
                or "check_hostname" in names and getattr(value, "value", None) is False):
            return node.lineno
    return None


def disabled_tls(file):
    for endings, pattern in TLS_PATTERNS:
        if file.path.endswith(endings):
            for number, text in file.added:
                if pattern.search(text):
                    yield Finding("medium", "Risky code", file.path, number, TLS_OFF)


def risky_python(file):
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("eval", "exec") and node.lineno in added):
            yield Finding("medium", "Risky code", file.path, node.lineno,
                          f"{node.func.id}() runs text as code; never give it outside input")
        if isinstance(node, ast.Call) and call_name(node) in SUBPROCESS_CALLS:
            # The call may be old and only the shell=True argument new.
            line = keyword_is(node, "shell", True)
            if line and {line, node.lineno} & added:
                yield Finding("medium", "Risky code", file.path, line,
                              "shell=True lets input run extra commands; pass a list instead")
        if (line := tls_off_line(node)) and line in added:
            yield Finding("medium", "Risky code", file.path, line, TLS_OFF)
        if isinstance(node, ast.ExceptHandler):
            if node.type is None and node.lineno in added:
                yield Finding("medium", "Risky code", file.path, node.lineno,
                              "Bare except also catches Ctrl+C and exit; name the error")
            # Either the except line or a pass under it may be the new part.
            lines = {node.lineno, *(statement.lineno for statement in node.body)}
            only_pass = all(isinstance(statement, ast.Pass) for statement in node.body)
            if only_pass and lines & added:
                yield Finding("medium", "Risky code", file.path, node.lineno,
                              "Error is silently ignored (except block only has pass)")


def optional_imports(tree):
    """Return the imports inside a try block that handles a missing module."""
    inside = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        caught = {getattr(name, "id", None) for handler in node.handlers if handler.type
                  for name in ast.walk(handler.type)}
        if caught & {"ImportError", "ModuleNotFoundError"}:
            inside.update(child for statement in node.body for child in ast.walk(statement))
    return inside


def installed(name):
    """Say whether this Python can import a top-level module, without importing it."""
    if name in sys.stdlib_module_names or name in sys.builtin_module_names:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except ValueError:
        return True  # already loaded in an unusual way


def missing_imports(file):
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    optional = optional_imports(tree)
    for node in ast.walk(tree):
        if node in optional or getattr(node, "lineno", None) not in added:
            continue
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        else:
            continue
        for name in dict.fromkeys(name.split(".")[0] for name in names):
            if name not in file.modules and not installed(name):
                yield Finding("medium", "Imports", file.path, node.lineno,
                              f"Cannot find module {name}; check the name or install it")


SQL = re.compile(r"\s*(?:SELECT\s.+?\sFROM\s|INSERT\s+INTO\s|UPDATE\s+\S+\s+SET\s"
                 r"|DELETE\s+FROM\s)", re.IGNORECASE | re.DOTALL)


def literal_text(node):
    """Return the text of a string expression, with "?" for each inserted value."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else "?"
    if isinstance(node, ast.JoinedStr):
        return "".join(map(literal_text, node.values))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return literal_text(node.left) + literal_text(node.right)
    return "?"


def formatted_string(node):
    """Return the text of a string that has values put into it, or None."""
    if isinstance(node, ast.JoinedStr):
        if any(isinstance(part, ast.FormattedValue) for part in node.values):
            return literal_text(node)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return literal_text(node.left)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = list(ast.walk(node))
        # Joining only constants is just a long string split in two.
        if any(isinstance(part, (ast.Name, ast.Attribute, ast.Subscript, ast.Call))
               for part in parts):
            return literal_text(node)
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"):
        return literal_text(node.func.value)
    return None


def looks_like_sql(text):
    # "Select a file from" is a sentence; queries are not written with one capital.
    match = SQL.match(text)
    word = match.group().split()[0] if match else ""
    return word.isupper() or word.islower()


def formatted_sql(file):
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    reported = set()  # one query can hold several joins
    for node in ast.walk(tree):
        text = formatted_string(node)
        if text is None or not looks_like_sql(text) or node.lineno in reported:
            continue
        if added.intersection(range(node.lineno, node.end_lineno + 1)):
            reported.add(node.lineno)
            yield Finding("medium", "Risky code", file.path, node.lineno,
                          "SQL built from text allows injection; pass values as parameters")


# Assigning an empty string only clears the element.
RAW_HTML = re.compile(r"""\.(?:inner|outer)HTML\s*\+?=(?!=)(?!\s*(?:""|''|``)\s*(?:;|$))""")
HTML_ENDINGS = (".js", ".jsx", ".ts", ".tsx", ".html", ".vue", ".svelte")


def raw_html(file):
    if not file.path.endswith(HTML_ENDINGS):
        return
    for number, text in file.added:
        if not text.lstrip().startswith("//") and RAW_HTML.search(text):
            yield Finding("medium", "Risky code", file.path, number,
                          "Setting HTML from text can run scripts; use textContent or clean it")


def mutable_defaults(file):
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        for value in node.args.defaults + node.args.kw_defaults:
            mutable = isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp,
                                         ast.DictComp, ast.SetComp))
            # An empty list() or dict() call is shared between calls in the same way.
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                mutable = value.func.id in ("list", "dict", "set", "bytearray")
            if mutable and value.lineno in added:
                yield Finding("medium", "Risky code", file.path, value.lineno,
                              "Default value is shared between calls; use None and create it inside")


def risky_code(file):
    yield from risky_python(file)
    yield from mutable_defaults(file)
    yield from formatted_sql(file)
    yield from disabled_tls(file)
    yield from raw_html(file)


LONG_FUNCTION = 50  # lines, counting the def line


def long_functions(file):
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        length = node.end_lineno - node.lineno + 1
        # An old long function is only mentioned when the change touches it.
        if length > LONG_FUNCTION and added.intersection(range(node.lineno, node.end_lineno + 1)):
            yield Finding("medium", "Tidiness", file.path, node.lineno,
                          f"{node.name}() is {length} lines long; consider splitting it")


def annotation_names(tree):
    """Return the names used inside quoted type hints such as x: "Path"."""
    names = set()
    for node in ast.walk(tree):
        for hint in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            for part in ast.walk(hint) if isinstance(hint, ast.AST) else ():
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    names.update(re.findall(r"\w+", part.value))
    return names


def exported_names(tree):
    """Return the names listed in __all__."""
    return {part.value for node in tree.body
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign))
            and any(getattr(target, "id", None) == "__all__"
                    for target in getattr(node, "targets", [getattr(node, "target", None)]))
            for part in ast.walk(node) if isinstance(part, ast.Constant)}


def unused_imports(file):
    # __init__.py imports names so that other files can use them.
    if file.path.rsplit("/", 1)[-1] == "__init__.py":
        return
    tree = parse_python(file)
    if tree is None:
        return
    added = {number for number, _ in file.added}
    lines = dict(file.added)
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    used |= annotation_names(tree) | exported_names(tree)
    optional = optional_imports(tree)  # often imported only to see if they are there
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)) or node in optional:
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        for alias in node.names:
            # "import x as x" marks a deliberate re-export.
            if alias.name == "*" or alias.asname == alias.name:
                continue
            name = alias.asname or alias.name.split(".")[0]
            if name in used or not {node.lineno, alias.lineno} & added:
                continue
            if any("# noqa" in lines.get(number, "") for number in (node.lineno, alias.lineno)):
                continue
            yield Finding("medium", "Tidiness", file.path, alias.lineno,
                          f"{name} is imported but never used")


def each(check):
    """Make a check of one file into a check of the whole change."""
    return lambda files: (finding for file in files for finding in check(file))


CHECKS = [
    ("Secrets", "No passwords or keys in the new lines", each(secrets)),
    ("Leftovers", "No debugging or merge leftovers",
     each(lambda file: [*leftovers(file), *local_paths(file), *localhost_urls(file)])),
    ("Syntax", "Changed Python, JSON and TOML files can be read", each(syntax)),
    ("Files", "No risky files added", each(added_files)),
    ("Tests", "Tests stay on and change along with the code", tests),
    ("Dependencies", "New packages are listed for you to check", each(new_dependencies)),
    ("Imports", "New Python imports can be found", each(missing_imports)),
    ("Risky code", "No risky habits in new code", each(risky_code)),
    ("Tidiness", "New Python code stays easy to read", each(lambda file: [*long_functions(file), *unused_imports(file)])),
]


def run(files):
    findings = [f for _, _, check in CHECKS for f in check(files)]
    return sorted(findings, key=lambda f: (f.level != "high", f.path, f.line))
