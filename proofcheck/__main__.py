"""Run with: python -m proofcheck [folder]"""
import argparse
import sys
import webbrowser
from pathlib import Path

from . import changes, checks, report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="proofcheck", description=__doc__)
    parser.add_argument("folder", nargs="?", default=".", help="git project to check")
    parser.add_argument("--html", default="proofcheck-report.html", help="report file")
    parser.add_argument("--open", action="store_true", help="open the report")
    args = parser.parse_args(argv)
    try:
        label, files = changes.collect(args.folder)
    except (RuntimeError, OSError) as error:
        print(f"ProofCheck could not read this project: {error}", file=sys.stderr)
        return 2
    findings = checks.run(files)
    page = Path(args.html).resolve()
    page.write_text(report.html(label, files, findings), encoding="utf-8")
    print(report.text(label, files, findings))
    print(f"Report: {page}")
    if args.open:
        webbrowser.open(page.as_uri())
    return 1 if any(f.level == "high" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
