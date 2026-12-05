"""Rebuild the static demo in docs/demo from the real UI in web/.

GitHub Pages serves docs/ from the repository root, so docs/demo is self-contained:
it gets copies of index.html, app.js and style.css, and demo.js answers /api/runs
from the saved runs in docs/demo/runs. No Python server and no API key.
"""
from pathlib import Path

root = Path(__file__).resolve().parent.parent
web = root / "web"
demo = root / "docs" / "demo"
demo.mkdir(parents=True, exist_ok=True)

html = (web / "index.html").read_text(encoding="utf-8")
banner = """  <section id="banner" class="banner" aria-labelledby="banner-title">
    <h2 id="banner-title">Static demo: saved runs, no API key</h2>
    <p>This page replays three precomputed runs from the committed cohort and one recorded live paper tick. The full app (any settings, live listing sample, new paper ticks) is the Python server: <code>python server.py</code>, then open <code>127.0.0.1:8765</code>.</p>
    <div id="presets" class="presets"></div>
  </section>

"""
replacements = [
    ('<link rel="stylesheet" href="/style.css">', '<link rel="stylesheet" href="style.css">'),
    ('<script src="/app.js"></script>',
     '<script src="demo.js"></script>\n<script src="app.js"></script>'),
    ('action="/api/backtest"', 'action="#"'),
]
for old, new in replacements:
    assert html.count(old) == 1, old
    html = html.replace(old, new)
assert html.count("  <search>") == 1
html = html.replace("  <search>", banner + "  <search>", 1)
html = html.replace("<title>", "<title>Static demo | ", 1)
(demo / "index.html").write_text(html, encoding="utf-8")

banner_css = """
/* Static demo banner (docs/demo, appended by tools/build_demo.py) */
.banner {
  margin: 0 0 1.5rem; padding: 1rem 1.25rem; border: 1px solid var(--line);
  border-radius: 0.5rem; background: var(--surface);
}
.banner h2 { margin: 0 0 0.4rem; font-size: 1.1rem; }
.banner p { margin: 0 0 0.75rem; color: var(--muted); }
.presets { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.presets button {
  font: inherit; min-height: 0; padding: 0.45rem 0.9rem; border-radius: 0.4rem;
  border: 1px solid var(--accent); background: var(--accent-soft); color: var(--ink);
  cursor: pointer;
}
.presets button:hover { border-color: var(--ink); }
"""
(demo / "style.css").write_text((web / "style.css").read_text(encoding="utf-8") + banner_css, encoding="utf-8")
(demo / "app.js").write_text((web / "app.js").read_text(encoding="utf-8"), encoding="utf-8")
print("wrote docs/demo/index.html, style.css, app.js")
