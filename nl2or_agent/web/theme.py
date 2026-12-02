"""Visual theme for the NL2OR NiceGUI app.

The page is a local single-user tool, so the theme stays lightweight: one
stylesheet, a KaTeX bundle from a CDN, and a small observer that typesets math
whenever NiceGUI swaps a Markdown element's content.
"""

from __future__ import annotations

from nicegui import ui

KATEX_VERSION = "0.16.11"

_HEAD_HTML = f"""
<link rel="stylesheet"
      href="https://cdn.jsdelivr.net/npm/katex@{KATEX_VERSION}/dist/katex.min.css">
<script defer
        src="https://cdn.jsdelivr.net/npm/katex@{KATEX_VERSION}/dist/katex.min.js"></script>
<script>
(function () {{
  function renderMath(root) {{
    if (!window.katex) return;
    var nodes = root.querySelectorAll(
      '.nl2or-math-inline:not([data-math-rendered]), ' +
      '.nl2or-math-block:not([data-math-rendered])'
    );
    nodes.forEach(function (el) {{
      try {{
        window.katex.render(el.textContent || '', el, {{
          displayMode: el.classList.contains('nl2or-math-block'),
          throwOnError: false,
          strict: false,
          trust: false
        }});
        el.setAttribute('data-math-rendered', '1');
      }} catch (error) {{
        /* Leave the raw LaTeX visible when a formula cannot be parsed. */
      }}
    }});
  }}
  window.nl2orRenderMath = renderMath;

  var timer = null;
  function schedule() {{
    clearTimeout(timer);
    timer = setTimeout(function () {{ renderMath(document); }}, 60);
  }}

  var attempts = 0;
  function boot() {{
    if (!window.katex && attempts++ < 60) {{
      setTimeout(boot, 100);
      return;
    }}
    renderMath(document);
    new MutationObserver(schedule).observe(document.body, {{
      childList: true,
      subtree: true
    }});
  }}

  if (document.readyState === 'loading') {{
    document.addEventListener('DOMContentLoaded', boot);
  }} else {{
    boot();
  }}
}})();
</script>
"""

_CSS = """
:root {
  --nl-primary: #4f46e5;
  --nl-primary-soft: #eef2ff;
  --nl-accent: #0d9488;
  --nl-surface: #ffffff;
  --nl-surface-soft: #f8fafc;
  --nl-border: #e2e8f0;
  --nl-text: #0f172a;
  --nl-muted: #64748b;
  --nl-shadow: 0 10px 30px rgba(15, 23, 42, 0.06);
  --nl-radius: 16px;
}

.body--dark {
  --nl-primary: #818cf8;
  --nl-primary-soft: #1e1b4b;
  --nl-accent: #2dd4bf;
  --nl-surface: #0f172a;
  --nl-surface-soft: #111827;
  --nl-border: #1e293b;
  --nl-text: #e2e8f0;
  --nl-muted: #94a3b8;
  --nl-shadow: 0 10px 30px rgba(0, 0, 0, 0.25);
}

body {
  font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", system-ui, sans-serif;
  color: var(--nl-text);
  background:
    radial-gradient(1200px 500px at 15% -10%, rgba(79, 70, 229, 0.10), transparent 60%),
    radial-gradient(900px 400px at 90% 0%, rgba(13, 148, 136, 0.08), transparent 55%),
    var(--nl-surface-soft);
}

.body--dark {
  background:
    radial-gradient(1200px 500px at 15% -10%, rgba(129, 140, 248, 0.12), transparent 60%),
    radial-gradient(900px 400px at 90% 0%, rgba(45, 212, 191, 0.08), transparent 55%),
    var(--nl-surface-soft);
}

.nicegui-content { padding: 0 !important; }
.q-page { min-height: 100vh; }

/* ---------------------------------------------------------------- top bar */
.nl2or-topbar {
  background: color-mix(in srgb, var(--nl-surface) 86%, transparent) !important;
  backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--nl-border);
  color: var(--nl-text);
}

.nl2or-topbar .q-btn { color: var(--nl-muted); }
.nl2or-brand-mark {
  width: 38px;
  height: 38px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  color: #fff;
  font-weight: 800;
  letter-spacing: -0.4px;
  background: linear-gradient(135deg, #4f46e5 0%, #0d9488 100%);
  box-shadow: 0 8px 18px rgba(79, 70, 229, 0.28);
}

.nl2or-brand-title { font-weight: 700; letter-spacing: -0.2px; line-height: 1.1; }

/* ---------------------------------------------------------------- drawer */
.nl2or-drawer {
  background: color-mix(in srgb, var(--nl-surface) 92%, transparent) !important;
  border-right: 1px solid var(--nl-border);
}

.nl2or-history-card {
  width: 100%;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid transparent;
  background: transparent;
  box-shadow: none;
  cursor: pointer;
  transition: background 120ms ease, border-color 120ms ease, transform 120ms ease;
}

.nl2or-history-card:hover {
  background: var(--nl-primary-soft);
  border-color: color-mix(in srgb, var(--nl-primary) 25%, transparent);
  transform: translateY(-1px);
}

.nl2or-history-card--active {
  background: var(--nl-primary-soft);
  border-color: color-mix(in srgb, var(--nl-primary) 40%, transparent);
}

.nl2or-history-preview {
  color: var(--nl-text);
  font-size: 14px;
  line-height: 1.45;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.nl2or-history-meta { color: var(--nl-muted); font-size: 12px; }

/* ---------------------------------------------------------------- layout */
.nl2or-main { max-width: 1240px; margin: 0 auto; }
.nl2or-tabs .q-tab { border-radius: 10px; min-height: 42px; }
.nl2or-tabs .q-tab--active { background: var(--nl-primary-soft); color: var(--nl-primary) !important; }
.nl2or-tabs .q-tabs__indicator { background: var(--nl-primary) !important; }
.nl2or-tabs .q-tab__indicator { color: var(--nl-primary) !important; }

.nl2or-card {
  background: var(--nl-surface);
  border: 1px solid var(--nl-border);
  border-radius: var(--nl-radius);
  box-shadow: var(--nl-shadow);
}

.nl2or-soft-card {
  background: var(--nl-surface);
  border: 1px solid var(--nl-border);
  border-radius: 14px;
}

.nl2or-stat {
  min-width: 132px;
  padding: 12px 14px;
  border-radius: 14px;
  border: 1px solid var(--nl-border);
  background: var(--nl-surface);
  box-shadow: var(--nl-shadow);
}

.nl2or-stat-value { font-size: 22px; font-weight: 750; line-height: 1.1; }
.nl2or-stat-label { color: var(--nl-muted); font-size: 12px; letter-spacing: 0.2px; }

/* ---------------------------------------------------------------- chat */
.nl2or-chat-scroll {
  height: calc(100vh - 300px);
  min-height: 280px;
  padding: 8px 2px 20px;
}

.nl2or-chat-inner { max-width: 880px; margin: 0 auto; }

.nl2or-chat .q-message-name { color: var(--nl-muted); font-size: 12px; }
.nl2or-chat .q-message-text {
  border-radius: 16px !important;
  box-shadow: none !important;
  font-size: 14px;
  line-height: 1.65;
  max-width: 100%;
  overflow-x: auto;
}
.nl2or-chat .q-message-text--sent {
  background: linear-gradient(135deg, #4f46e5, #4338ca) !important;
  color: #fff !important;
  max-width: 82%;
}
.nl2or-chat .q-message-text--received {
  background: var(--nl-surface) !important;
  color: var(--nl-text) !important;
  border: 1px solid var(--nl-border);
}
.nl2or-chat .q-message-text--sent .nl2or-md,
.nl2or-chat .q-message-text--sent .nl2or-md * { color: #fff !important; }
.nl2or-chat .q-message-text--sent a { color: #c7d2fe !important; }
.nl2or-chat .q-message-text--sent .nl2or-md table {
  border-color: rgba(255, 255, 255, 0.25);
  background: rgba(255, 255, 255, 0.08);
}
.nl2or-chat .q-message-text--sent .nl2or-md thead th {
  background: rgba(255, 255, 255, 0.18);
  border-color: rgba(255, 255, 255, 0.25);
  color: #fff;
}
.nl2or-chat .q-message-text--sent .nl2or-md tbody td {
  border-color: rgba(255, 255, 255, 0.18);
}
.nl2or-chat .q-message-text--sent .nl2or-md tbody tr:hover td {
  background: rgba(255, 255, 255, 0.08);
}

.nl2or-composer {
  border-radius: 18px !important;
  border: 1px solid var(--nl-border) !important;
  background: var(--nl-surface) !important;
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.10) !important;
}
.nl2or-composer .q-field__control { min-height: 52px; }

.nl2or-empty-icon {
  width: 58px;
  height: 58px;
  border-radius: 18px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, #4f46e5, #0d9488);
  box-shadow: 0 12px 26px rgba(79, 70, 229, 0.25);
}

/* ---------------------------------------------------------------- steps */
.nl2or-step {
  border-left: 2px solid color-mix(in srgb, var(--nl-primary) 28%, transparent);
  padding: 2px 0 2px 12px;
  margin: 4px 0;
}
.nl2or-step-title { font-size: 13px; font-weight: 600; }
.nl2or-step-detail { color: var(--nl-muted); font-size: 13px; }
.nl2or-step-detail pre { max-height: 260px; }

/* ---------------------------------------------------------------- markdown */
.nl2or-md { color: var(--nl-text); font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.nl2or-md > :first-child { margin-top: 0 !important; }
.nl2or-md > :last-child { margin-bottom: 0 !important; }
.nl2or-md h1 { font-size: 24px; font-weight: 750; margin: 18px 0 10px; }
.nl2or-md h2 { font-size: 19px; font-weight: 720; margin: 20px 0 10px; }
.nl2or-md h3 { font-size: 16px; font-weight: 700; margin: 16px 0 8px; }
.nl2or-md h4 { font-size: 14px; font-weight: 700; margin: 14px 0 6px; }
.nl2or-md p { margin: 8px 0; }
.nl2or-md ul, .nl2or-md ol { margin: 8px 0; padding-left: 22px; }
.nl2or-md li { margin: 3px 0; }
.nl2or-md a { color: var(--nl-primary); text-decoration: none; }
.nl2or-md a:hover { text-decoration: underline; }
.nl2or-md hr { border: 0; border-top: 1px solid var(--nl-border); margin: 18px 0; }
.nl2or-md blockquote {
  margin: 10px 0;
  padding: 8px 14px;
  border-left: 3px solid var(--nl-primary);
  background: var(--nl-primary-soft);
  border-radius: 0 10px 10px 0;
  color: var(--nl-muted);
}
.nl2or-md code {
  font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
  font-size: 0.88em;
  padding: 1px 5px;
  border-radius: 5px;
  background: color-mix(in srgb, var(--nl-muted) 12%, transparent);
}
.nl2or-md pre {
  margin: 10px 0;
  padding: 12px 14px;
  border-radius: 12px;
  overflow-x: auto;
  background: #0b1220;
  border: 1px solid #1e293b;
}
.nl2or-md pre code { padding: 0; background: transparent; color: #e2e8f0; font-size: 12.5px; }
.nl2or-md table {
  width: 100%;
  margin: 10px 0;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 13px;
  border: 1px solid var(--nl-border);
  border-radius: 10px;
  overflow: hidden;
}
.nl2or-md thead th {
  text-align: left;
  font-weight: 650;
  color: var(--nl-muted);
  background: var(--nl-surface-soft);
  padding: 7px 10px;
  border-bottom: 1px solid var(--nl-border);
  white-space: nowrap;
}
.nl2or-md tbody td {
  padding: 7px 10px;
  border-bottom: 1px solid color-mix(in srgb, var(--nl-border) 65%, transparent);
  vertical-align: top;
}
.nl2or-md tbody tr:last-child td { border-bottom: 0; }
.nl2or-md tbody tr:hover td { background: color-mix(in srgb, var(--nl-primary-soft) 55%, transparent); }

.nl2or-math-inline { white-space: nowrap; }
.nl2or-math-block {
  display: block;
  margin: 10px 0;
  padding: 6px 2px;
  overflow-x: auto;
  overflow-y: hidden;
}
.nl2or-md .katex { font-size: 1.02em; }
.nl2or-md .katex-display { margin: 6px 0; }

/* ---------------------------------------------------------------- code */
.nl2or-code-output {
  background: #0b1220;
  color: #dbeafe;
  border-radius: 12px;
  border: 1px solid #1e293b;
  font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
  font-size: 12.5px;
  white-space: pre-wrap;
  overflow: auto;
  max-height: 340px;
  padding: 12px 14px;
}

.nl2or-file-row {
  border-radius: 10px;
  border: 1px solid transparent;
  cursor: pointer;
  padding: 8px 10px;
}
.nl2or-file-row:hover { background: var(--nl-primary-soft); }
.nl2or-file-row--active {
  background: var(--nl-primary-soft);
  border-color: color-mix(in srgb, var(--nl-primary) 35%, transparent);
}

.nl2or-muted { color: var(--nl-muted); }
.nl2or-mono { font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace; }
.nl2or-scroll-y { overflow-y: auto; }

footer { display: none !important; }
"""


def install_theme() -> None:
    """Add the KaTeX head bundle and the app stylesheet to the current page."""
    ui.add_head_html(_HEAD_HTML)
    ui.add_css(_CSS)


__all__ = ["install_theme"]
