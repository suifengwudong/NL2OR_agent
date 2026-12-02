"""Markdown rendering with LaTeX protection for the NiceGUI UI.

NiceGUI's built-in ``ui.markdown`` is based on markdown2, which treats
backslashes before punctuation as escapes and therefore corrupts LaTeX such as
``\\{0,1\\}``.  We render Markdown ourselves with ``markdown-it-py`` and pull
math segments out before parsing, then put them back as elements that the
browser-side KaTeX renderer picks up.
"""

from __future__ import annotations

import html
import re

from markdown_it import MarkdownIt
from nicegui import ui

_MD = (
    MarkdownIt("commonmark", {"html": False, "breaks": True})
    .enable("table")
    .enable("strikethrough")
)

# Fenced code blocks, indented/tilde fences, and inline code.  Math inside
# these must stay literal.
_CODE_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)")

# Display math first, then inline math.  A preceding backslash opts out so a
# literal ``\$`` does not start a formula.
_MATH_RE = re.compile(r"(?<!\\)(\$\$.*?\$\$|\$[^$\n]+?\$)", re.DOTALL)


def render_markdown(text: str) -> str:
    """Render Markdown to HTML, preserving LaTeX for client-side KaTeX."""
    if not text:
        return ""

    tokens: list[str] = []

    def protect(match: re.Match[str]) -> str:
        tokens.append(match.group(1))
        return f"NL2ORMATHTOKEN{len(tokens) - 1}X"

    parts = _CODE_RE.split(text)
    protected = "".join(
        part if _CODE_RE.fullmatch(part) else _MATH_RE.sub(protect, part) for part in parts
    )
    rendered = _MD.render(protected)

    for index, token in enumerate(tokens):
        display = token.startswith("$$")
        inner = token[2:-2] if display else token[1:-1]
        tag = "div" if display else "span"
        css_class = "nl2or-math-block" if display else "nl2or-math-inline"
        replacement = f'<{tag} class="{css_class}">{html.escape(inner, quote=False)}</{tag}>'
        marker = f"NL2ORMATHTOKEN{index}X"
        if display:
            # A display formula is usually its own paragraph; replace the
            # paragraph rather than nesting a div inside a p.
            rendered = rendered.replace(f"<p>{marker}</p>", replacement)
        rendered = rendered.replace(marker, replacement)

    return rendered


class MathMarkdown(ui.html):
    """``ui.html`` that renders Markdown and leaves math for KaTeX."""

    def __init__(self, content: str = "", **kwargs) -> None:
        super().__init__(render_markdown(content), **kwargs)
        self.classes("nl2or-md")

    def set_content(self, content: str) -> None:  # noqa: D102 - inherit docstring
        super().set_content(render_markdown(content))


__all__ = ["MathMarkdown", "render_markdown"]
