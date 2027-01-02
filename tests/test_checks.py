import subprocess
import tempfile
import unittest
from pathlib import Path

from proofcheck import changes, checks, report


def run_git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


class ProofCheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        run_git(self.root, "init", "-q")

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def commit(self):
        run_git(self.root, "add", "-A")
        run_git(self.root, "commit", "-q", "-m", "x")

    def results(self):
        label, files = changes.collect(self.root)
        return label, files, checks.run(files)

    def test_clean_change_passes(self):
        self.write("a.py", "x = 1\n")
        self.assertEqual(self.results()[2], [])

    def test_secret_is_found_but_never_printed(self):
        value = "hunter2" + "hunter2"
        self.write("a.py", f'password = "{value}"\n')
        label, files, findings = self.results()
        self.assertEqual([f.check for f in findings], ["Secrets"])
        self.assertNotIn(value, report.html(label, files, findings))
        self.assertNotIn(value, report.text(label, files, findings))

    def test_slack_token_is_found_but_never_printed(self):
        value = "-".join(["xoxb", "1234567890", "abcdefghij"])
        self.write("a.txt", f"SLACK={value}\n")
        label, files, findings = self.results()
        self.assertEqual([f.message for f in findings], ["Possible Slack token"])
        self.assertNotIn(value, report.html(label, files, findings))
        self.assertNotIn(value, report.text(label, files, findings))

    def test_google_api_key_is_found_but_never_printed(self):
        value = "AI" + "za" + "a1B2c3D4e5" * 3 + "f6G7-"
        self.write("a.txt", f"MAPS={value}\n")
        label, files, findings = self.results()
        self.assertEqual([f.message for f in findings], ["Possible Google API key"])
        self.assertNotIn(value, report.html(label, files, findings))
        self.assertNotIn(value, report.text(label, files, findings))

    def test_broken_python_is_found(self):
        self.write("a.py", "def (:\n")
        self.assertEqual(self.results()[2][0].check, "Syntax")

    def test_only_new_lines_are_checked(self):
        self.write("a.js", "console.log(1);\n")
        self.commit()
        self.write("a.js", "console.log(1);\ndebugger;\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.message) for f in findings], [(2, "debugger statement")])

    def test_todo_and_fixme_are_flagged_only_in_new_lines(self):
        self.write("a.py", "# TODO: old\n")
        self.commit()
        self.write("a.py", "# TODO: old\n# FIXME: new\nx = 1  # TODO\ntodos = []\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.level, f.message) for f in findings],
                         [(2, "medium", "FIXME left in"), (3, "medium", "TODO left in")])

    def test_last_commit_is_checked_when_nothing_is_pending(self):
        self.write("a.py", "breakpoint()\n")
        self.commit()
        label, _, findings = self.results()
        self.assertEqual(label, "last commit")
        self.assertEqual(len(findings), 1)

    def test_added_env_file_is_flagged_but_examples_are_not(self):
        self.write("a.txt", "x\n")
        self.commit()
        self.write(".env", "")
        self.write("prod.env", "A=1\n")
        self.write(".env.example", "A=\n")
        run_git(self.root, "add", "prod.env")
        _, _, findings = self.results()
        self.assertEqual([f.path for f in findings], [".env", "prod.env"])
        self.commit()
        label, _, findings = self.results()
        self.assertEqual(label, "last commit")
        self.assertEqual([f.path for f in findings], [".env", "prod.env"])

    def test_edited_env_file_is_not_flagged(self):
        self.write(".env", "A=1\n")
        self.commit()
        self.write(".env", "A=2\n")
        self.assertEqual(self.results()[2], [])

    def test_large_added_file_is_flagged(self):
        self.write("small.txt", "x\n")
        (self.root / "big.bin").write_bytes(b"\0" * 1_500_000)
        expected = [("big.bin", "Large file added (1.5 MB)")]
        self.assertEqual([(f.path, f.message) for f in self.results()[2]], expected)
        self.commit()
        label, _, findings = self.results()
        self.assertEqual(label, "last commit")
        self.assertEqual([(f.path, f.message) for f in findings], expected)

    def test_broken_json_is_found(self):
        self.write("ok.json", '\ufeff{"a": 1}\n')
        self.write("tsconfig.json", "// comments are fine here\n{}\n")
        self.write("bad.json", '{\n  "a": 1,\n}\n')
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.check, f.level) for f in findings],
                         [("bad.json", "Syntax", "high")])
        self.assertIn("JSON cannot be read", findings[0].message)

    @unittest.skipIf(checks.tomllib is None, "TOML needs Python 3.11+")
    def test_broken_toml_is_found(self):
        self.write("ok.toml", "[tool]\nname = 'a'\n")
        self.write("bad.toml", "[tool]\nname = \n")
        self.write("open.toml", 'a = """\nx\n')
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line, f.message) for f in findings],
                         [("bad.toml", 2, "TOML cannot be read"),
                          ("open.toml", 2, "TOML cannot be read")])

    def test_new_bare_except_is_flagged(self):
        old = "try:\n    x = 1\nexcept:\n    x = 2\n"
        self.write("a.py", old)
        self.commit()
        self.write("a.py", old + "try:\n    x = 3\nexcept ValueError:\n    x = 4\n"
                   "try:\n    x = 5\nexcept:\n    x = 6\ns = 'except:'\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check, f.level) for f in findings],
                         [(11, "Risky code", "medium")])

    def test_except_that_only_passes_is_flagged(self):
        old = "try:\n    x = 1\nexcept OSError:\n    pass\n"
        self.write("a.py", old + "try:\n    x = 2\nexcept KeyError:\n    x = 3\n")
        self.commit()
        self.assertEqual([f.line for f in self.results()[2]], [3])
        self.write("a.py", old + "try:\n    x = 2\nexcept KeyError:\n    pass\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.message) for f in findings],
                         [(7, "Error is silently ignored (except block only has pass)")])

    def test_new_eval_and_exec_are_flagged(self):
        self.write("a.py", "eval('1')\n")
        self.commit()
        self.write("a.py", "eval('1')\nexec('x = 1')\ny = eval('2')\nmodel.eval()\ns = 'eval(x)'\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check) for f in findings],
                         [(2, "Risky code"), (3, "Risky code")])

    def test_shell_true_is_flagged_in_subprocess_calls(self):
        old = "import subprocess\nsubprocess.run(\n    'ls',\n)\n"
        self.write("a.py", old)
        self.commit()
        self.write("a.py", old.replace("'ls',\n", "'ls',\n    shell=True,\n")
                   + "subprocess.Popen('ls', shell=True)\nsubprocess.run(['ls'], shell=False)\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check) for f in findings],
                         [(4, "Risky code"), (6, "Risky code")])

    def test_disabled_tls_checks_are_flagged(self):
        self.write("a.py", "import requests, ssl\n"
                   "requests.get(url, verify=False)\n"
                   "c = ssl._create_unverified_context()\n"
                   "c.check_hostname = False\n"
                   "c.verify_mode = ssl.CERT_NONE\n"
                   "requests.get(url, verify=True)\n"
                   "jwt.decode(token, verify=False)\n")
        self.write("b.js", "const a = { rejectUnauthorized: false };\n")
        self.write("c.go", "cfg := &tls.Config{InsecureSkipVerify: true}\n")
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line) for f in findings],
                         [("a.py", 2), ("a.py", 3), ("a.py", 4), ("a.py", 5),
                          ("b.js", 1), ("c.go", 1)])

    def test_new_skipped_tests_are_flagged(self):
        self.write("test_a.py", "import unittest\n"
                   "@unittest.skip('later')\n"
                   "def test_a(): pass\n"
                   "@pytest.mark.xfail\n"
                   "def test_b(): pass\n"
                   "@unittest.skipIf(False, 'x')\n"
                   "def test_c(): pass\n")
        self.write("a.test.js", "it.skip('a', f);\nxdescribe('b', f);\nit('c', f);\nexit(1);\n")
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line, f.check) for f in findings],
                         [("a.test.js", 1, "Tests"), ("a.test.js", 2, "Tests"),
                          ("test_a.py", 2, "Tests"), ("test_a.py", 4, "Tests")])

    def test_code_without_a_test_change_is_flagged(self):
        code = "# a comment\n\n" + "".join(f"x{n} = {n}\n" for n in range(10))
        self.write("a.py", code)
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line, f.message) for f in findings],
                         [("a.py", 3, "10 new lines of code, but no test file changed")])
        self.write("test_a.py", "import a\nassert a\n")
        self.assertEqual(self.results()[2], [])

    def test_small_change_without_a_test_passes(self):
        self.write("a.py", "".join(f"x{n} = {n}\n" for n in range(9)))
        self.write("notes.txt", "line\n" * 20)
        self.assertEqual(self.results()[2], [])

    def test_only_newly_added_dependencies_are_listed(self):
        self.write("requirements.txt", "requests==1.0\n")
        self.write("package.json", '{"dependencies": {"react": "1"}}\n')
        self.commit()
        self.write("requirements.txt", "# web\nrequests==2.0\nFlask_Cors>=1\n-r other.txt\n")
        self.write("package.json",
                   '{"dependencies": {"react": "2"},\n "devDependencies": {"jest": "1"}}\n')
        expected = [("package.json", 2, "New dependency: jest"),
                    ("requirements.txt", 3, "New dependency: flask-cors")]
        self.assertEqual([(f.path, f.line, f.message) for f in self.results()[2]], expected)
        self.commit()
        label, _, findings = self.results()
        self.assertEqual(label, "last commit")
        self.assertEqual([(f.path, f.line, f.message) for f in findings], expected)

    @unittest.skipIf(checks.tomllib is None, "TOML needs Python 3.11+")
    def test_dependencies_in_a_new_pyproject_are_listed(self):
        self.write("pyproject.toml", '[project]\nname = "a"\ndependencies = ["httpx>=1"]\n')
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check, f.message) for f in findings],
                         [(3, "Dependencies", "New dependency: httpx")])

    def test_new_imports_that_cannot_be_found_are_flagged(self):
        (self.root / "src" / "mypkg").mkdir(parents=True)
        self.write("src/mypkg/__init__.py", "")
        self.write("helper.py", "")
        missing = "no_such_" + "module"
        self.write("a.py", "import os, helper, mypkg\n"
                   "from . import sibling\n"
                   f"import {missing}.sub\n"
                   f"from {missing}_two import thing\n"
                   "try:\n"
                   f"    import {missing}_three\n"
                   "except ImportError:\n"
                   "    thing = None\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check, f.message) for f in findings if f.check == "Imports"],
                         [(3, "Imports", f"Cannot find module {missing}; check the name or install it"),
                          (4, "Imports",
                           f"Cannot find module {missing}_two; check the name or install it")])

    def test_new_dependencies_without_a_version_are_flagged(self):
        self.write("requirements.txt", "old-one\n")
        self.commit()
        self.write("requirements.txt", "old-one\nflask\nrich[jupyter]  # colours\n"
                   "httpx==1.0\nattrs>=2\n")
        self.write("package.json", '{"dependencies": {"a": "*", "b": "latest", "c": "^1.0.0"}}\n')
        _, _, findings = self.results()
        unpinned = [f.message.split()[0] for f in findings if "has no version" in f.message]
        self.assertEqual(unpinned, ["a", "b", "flask", "rich"])

    def test_sql_built_with_string_formatting_is_flagged(self):
        self.write("a.py", 'a = f"SELECT * FROM t WHERE id = {x}"\n'
                   'b = "DELETE FROM t WHERE id = %s" % x\n'
                   'c = "insert into t values ({})".format(x)\n'
                   'd = "UPDATE t SET a = " + x + " WHERE b = " + y\n'
                   'db.execute("SELECT * FROM t WHERE id = ?", (x,))\n'
                   'e = "SELECT a " + "FROM t"\n'
                   'f = f"Select a file from {folder}" if 0 else "%s items" % x\n')
        _, _, findings = self.results()
        self.assertEqual([f.line for f in findings if "SQL" in f.message], [1, 2, 3, 4])

    def test_inner_html_assignments_are_flagged(self):
        self.write("a.js", "a.innerHTML = name;\n"
                   "b.outerHTML += row;\n"
                   'c.innerHTML = "";\n'
                   'if (d.innerHTML === "") {}\n'
                   "// e.innerHTML = name;\n"
                   "f.textContent = name;\n")
        _, _, findings = self.results()
        self.assertEqual([f.line for f in findings if "HTML" in f.message], [1, 2])

    def test_home_folder_paths_are_flagged(self):
        self.write("a.py", 'a = "/home/sam/data.csv"\n'
                   'b = "/Users/sam/data.csv"\n'
                   'c = r"C:\\Users\\sam\\data.csv"\n'
                   'd = "https://example.com/home/news/"\n'
                   'e = "data/home/file.csv"\n')
        self.write("notes.md", "Saved in /home/sam/data.csv\n")
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line) for f in findings],
                         [("a.py", 1), ("a.py", 2), ("a.py", 3)])

    def test_localhost_urls_are_flagged_outside_tests(self):
        self.write("a.js", 'a = "http://localhost:3000/api";\n'
                   'b = "ws://127.0.0.1/live";\n'
                   'c = "https://localhost.example.com";\n'
                   "// open http://localhost:3000\n")
        self.write("a.test.js", 'd = "http://localhost:3000";\n')
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line) for f in findings if "localhost" in f.message],
                         [("a.js", 1), ("a.js", 2)])

    def test_long_functions_are_flagged_when_touched(self):
        body = "".join(f"    x{n} = {n}\n" for n in range(50))
        old = "def old():\n" + body
        self.write("test_a.py", old)
        self.commit()
        self.write("test_a.py", old + "def fits():\n" + body[:body.index("    x49")]
                   + "async def long():\n" + body)
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check, f.message) for f in findings],
                         [(102, "Tidiness", "long() is 51 lines long; consider splitting it")])

    def test_new_unused_imports_are_flagged(self):
        self.write("a.py", "from __future__ import annotations\n"
                   "import os\n"
                   "import os.path as osp\n"
                   "import json, re\n"
                   "from pathlib import Path\n"
                   "from typing import (Any,\n"
                   "                    List)\n"
                   "import sys  # noqa\n"
                   "from abc import ABC as ABC\n"
                   "from enum import Enum\n"
                   "__all__ = ['Enum']\n"
                   'def f(p: "Path") -> Any:\n'
                   "    return json.dumps(os.sep)\n")
        self.write("__init__.py", "import os\n")
        _, _, findings = self.results()
        self.assertEqual([(f.path, f.line, f.message.split()[0]) for f in findings
                          if f.check == "Tidiness"],
                         [("a.py", 3, "osp"), ("a.py", 4, "re"), ("a.py", 7, "List")])

    def test_new_mutable_default_arguments_are_flagged(self):
        self.write("a.py", "def old(a=[]): pass\n")
        self.commit()
        self.write("a.py", "def old(a=[]): pass\n"
                   "def f(a={}): pass\n"
                   "async def g(*, b=set()): pass\n"
                   "h = lambda c=[]: c\n"
                   "def ok(a=None, b=(), c='x', d=frozenset()): pass\n")
        _, _, findings = self.results()
        self.assertEqual([(f.line, f.check) for f in findings],
                         [(2, "Risky code"), (3, "Risky code"), (4, "Risky code")])


if __name__ == "__main__":
    unittest.main()
