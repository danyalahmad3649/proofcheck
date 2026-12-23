"""Show the results in the terminal and as a single web page."""
from html import escape

from .checks import CHECKS


def verdict(findings):
    if any(f.level == "high" for f in findings):
        return "Fix before you push", "#d64545"
    if findings:
        return "Worth a second look", "#d99000"
    return "Nothing found", "#238a57"


def text(label, files, findings):
    lines = [f"ProofCheck: {len(files)} file(s) in {label}", verdict(findings)[0]]
    lines += [f"  [{f.level}] {f.path}:{f.line}  {f.message}" for f in findings]
    return "\n".join(lines)


def html(label, files, findings):
    title, colour = verdict(findings)
    cards = ""
    for name, promise, _ in CHECKS:
        count = sum(f.check == name for f in findings)
        state = f"{count} to review" if count else "Passed"
        cards += (f'<div class="card {"bad" if count else "good"}"><b>{escape(name)}</b>'
                  f"<span>{state}</span><p>{escape(promise)}</p></div>")
    rows = "".join(
        f'<li class="{f.level}"><code>{escape(f.path)}:{f.line}</code> {escape(f.message)}</li>'
        for f in findings)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ProofCheck report</title>
<style>
 body{{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1c2330}}
 main{{max-width:760px;margin:auto;padding:24px 16px}}
 header{{background:{colour};color:#fff;border-radius:16px;padding:24px}}
 h1{{margin:0;font-size:1.7rem}}
 .cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}}
 .card{{background:#fff;border-radius:12px;padding:16px;border-top:5px solid #238a57}}
 .card.bad{{border-color:#d64545}} .card b{{display:block}}
 .card p{{margin:6px 0 0;color:#5b6474;font-size:.9rem}}
 ul{{list-style:none;padding:0}}
 li{{background:#fff;border-left:5px solid #d99000;border-radius:8px;padding:12px;margin:8px 0;overflow-wrap:anywhere}}
 li.high{{border-color:#d64545}}
</style></head><body><main>
<header><h1>{title}</h1>{len(files)} file(s) checked in {escape(label)}</header>
<div class="cards">{cards}</div>
<ul>{rows}</ul>
</main></body></html>
"""
