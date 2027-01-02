# ProofCheck

A quick second look at your latest code changes, before you push them. Useful when an AI
assistant wrote part of the code.

ProofCheck reads your uncommitted changes (or the last commit if there are none) and makes a
one-page visual report.

## Run it

Needs Python 3.10+ and Git. No packages to install.

```sh
python -m proofcheck path/to/your/project --open
```

Run that from the ProofCheck folder. The exit code is `1` when something serious is found.

## What it checks today

- Passwords, keys, Slack tokens and Google API keys in new lines (the value is never copied into the report)
- Debugger calls, `console.log` and merge conflict markers
- `TODO` and `FIXME` notes in new lines
- `localhost` web addresses outside tests and documents
- Paths into a home folder, such as `/home/name/` or `C:\Users\name` (Markdown and
  reStructuredText files are allowed)
- Python, JSON and TOML files that no longer parse (TOML needs Python 3.11+)
- New Python imports that cannot be found in the project or in the Python running ProofCheck
  (imports guarded by `except ImportError` are allowed)
- Python functions longer than 50 lines, when the change touches them
- New Python imports that are never used (`__init__.py` and lines marked `# noqa` are allowed)
- Bare `except:` in new Python lines
- Lists, dicts and sets used as default arguments in new Python lines
- `eval()` and `exec()` calls in new Python lines
- SQL queries built by formatting or joining strings in new Python lines
- `shell=True` in new subprocess calls
- Turned-off TLS certificate checks in new Python, JavaScript, TypeScript and Go lines
- `innerHTML` and `outerHTML` assignments in web code (clearing with an empty string is fine)
- `except` blocks that only `pass`, hiding errors
- Newly skipped or disabled tests in Python, JavaScript and TypeScript
- Ten or more new lines of Python, JavaScript, TypeScript or Go with no test file changed
- Newly added dependencies in `requirements*.txt`, `package.json` and `pyproject.toml`
  (`[project]` table, Python 3.11+)
- Newly added dependencies listed without any version
- Newly added `.env` files (examples such as `.env.example` are allowed)
- Added files larger than 1 MB

It uses simple patterns, so it can miss problems and raise false alarms. A clean report does
not prove the code is correct.

## Tests

```sh
python -m unittest discover -s tests
```

See [ROADMAP.md](ROADMAP.md) for what comes next.
