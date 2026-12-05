"""Tiny dependency-free SVG chart helpers for the experiment report."""

from __future__ import annotations

import math
from html import escape

SERIES_COLORS = ["#2f6fde", "#8fb3f5", "#e07a1f", "#f5bd85", "#1d9a6c", "#9b4dca"]
BACKEND_COLORS = {"b1": "#2f6fde", "b2": "#e07a1f", "b3": "#1d9a6c"}


def nice_max(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(value))
    for f in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if f * exp >= value:
            return f * exp
    return 10 * exp


def _fmt(v: float) -> str:
    if v >= 100:
        return f"{v:.0f}"
    if v >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _legend(names: list[str], colors: list[str], x: float, y: float) -> str:
    parts, cx = [], x
    for name, color in zip(names, colors):
        parts.append(f'<rect x="{cx}" y="{y - 9}" width="10" height="10" rx="2" fill="{color}"/>'
                     f'<text x="{cx + 14}" y="{y}" class="lbl">{escape(name)}</text>')
        cx += 22 + 7.2 * len(name)
    return "".join(parts)


def grouped_bars(title: str, groups: list[str], series: list[str], values: dict, errors: dict | None = None,
                 unit: str = "", width: int = 760, height: int = 300) -> str:
    """values[(group, series)] = number or None. errors likewise (std)."""
    errors = errors or {}
    left, right, top, bottom = 56, 16, 40, 44
    plot_w, plot_h = width - left - right, height - top - bottom
    peak = max([(values.get(k) or 0) + (errors.get(k) or 0) for k in values] + [0])
    ymax = nice_max(peak * 1.08)
    y = lambda v: top + plot_h * (1 - v / ymax)  # noqa: E731
    colors = SERIES_COLORS[: len(series)]
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
           f'<text x="{left}" y="18" class="ttl">{escape(title)}</text>',
           _legend(series, colors, left, 34)]
    for i in range(5):
        v = ymax * i / 4
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{left - 6}" y="{y(v) + 4:.1f}" class="tick" text-anchor="end">{_fmt(v)}</text>')
    out.append(f'<text x="14" y="{top + plot_h / 2}" class="tick" transform="rotate(-90 14 {top + plot_h / 2})" '
               f'text-anchor="middle">{escape(unit)}</text>')
    group_w = plot_w / max(len(groups), 1)
    bar_w = min(34.0, group_w * 0.8 / max(len(series), 1))
    for gi, group in enumerate(groups):
        gx = left + gi * group_w + (group_w - bar_w * len(series)) / 2
        for si, name in enumerate(series):
            v = values.get((group, name))
            x = gx + si * bar_w
            if v is None:
                continue
            out.append(f'<rect x="{x + 1:.1f}" y="{y(v):.1f}" width="{bar_w - 2:.1f}" '
                       f'height="{max(0.0, top + plot_h - y(v)):.1f}" rx="2" fill="{colors[si]}">'
                       f'<title>{escape(name)} @ {escape(group)}: {_fmt(v)} {escape(unit)}</title></rect>')
            e = errors.get((group, name))
            if e:
                cx = x + bar_w / 2
                out.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(v + e):.1f}" y2="{y(max(v - e, 0)):.1f}" '
                           f'class="err"/><line x1="{cx - 4:.1f}" x2="{cx + 4:.1f}" y1="{y(v + e):.1f}" '
                           f'y2="{y(v + e):.1f}" class="err"/>')
        out.append(f'<text x="{left + gi * group_w + group_w / 2:.1f}" y="{height - bottom + 18}" class="lbl" '
                   f'text-anchor="middle">{escape(group)}</text>')
    out.append("</svg>")
    return "".join(out)


def timeline(title: str, rows: list[dict], backends: list[str], markers: list[tuple[float, str]],
             width: int = 760, height: int = 280) -> str:
    """Per-second successful requests per backend, failed requests, and event markers."""
    left, right, top, bottom = 56, 16, 40, 36
    plot_w, plot_h = width - left - right, height - top - bottom
    n = max(len(rows), 1)
    peak = max([max([r["per_backend"].get(b, 0) for b in backends] + [r["failed"]]) for r in rows] + [1])
    ymax = nice_max(peak * 1.1)
    x = lambda t: left + plot_w * t / n  # noqa: E731
    y = lambda v: top + plot_h * (1 - v / ymax)  # noqa: E731
    names = backends + ["failed"]
    colors = [BACKEND_COLORS.get(b, "#888") for b in backends] + ["#c0362c"]
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
           f'<text x="{left}" y="18" class="ttl">{escape(title)}</text>', _legend(names, colors, left, 34)]
    for i in range(5):
        v = ymax * i / 4
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{left - 6}" y="{y(v) + 4:.1f}" class="tick" text-anchor="end">{_fmt(v)}</text>')
    step = 5 if n <= 30 else 10
    for t in range(0, n + 1, step):
        out.append(f'<text x="{x(t):.1f}" y="{height - bottom + 16}" class="tick" text-anchor="middle">{t}s</text>')
    for i, (t, label) in enumerate(markers):  # alternate label heights so close markers do not overlap
        out.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top}" y2="{top + plot_h}" class="mark"/>'
                   f'<text x="{x(t) + 3:.1f}" y="{top + 10 + (i % 2) * 12}" class="tick">{escape(label)}</text>')
    for name, color in zip(names, colors):
        if name == "failed":
            pts = [(r["t"] + 0.5, r["failed"]) for r in rows]
        else:
            pts = [(r["t"] + 0.5, r["per_backend"].get(name, 0)) for r in rows]
        path = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in pts)
        dash = ' stroke-dasharray="4 3"' if name == "failed" else ""
        out.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"{dash}/>')
    out.append(f'<text x="14" y="{top + plot_h / 2}" class="tick" transform="rotate(-90 14 {top + plot_h / 2})" '
               f'text-anchor="middle">requests / s</text>')
    out.append("</svg>")
    return "".join(out)


def stacked_share(title: str, rows: list[tuple[str, dict[str, float]]], backends: list[str],
                  width: int = 760) -> str:
    """Horizontal 100% stacked bars: rows = [(label, {backend: share 0..1})]."""
    left, right, top, row_h = 150, 16, 44, 30
    height = top + row_h * len(rows) + 10
    plot_w = width - left - right
    colors = [BACKEND_COLORS.get(b, "#888") for b in backends]
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
           f'<text x="{left}" y="18" class="ttl">{escape(title)}</text>', _legend(backends, colors, left, 34)]
    for i, (label, shares) in enumerate(rows):
        yy = top + i * row_h + 4
        out.append(f'<text x="{left - 8}" y="{yy + 15}" class="lbl" text-anchor="end">{escape(label)}</text>')
        cx = left
        for b, color in zip(backends, colors):
            w = plot_w * shares.get(b, 0)
            if w <= 0:
                continue
            out.append(f'<rect x="{cx:.1f}" y="{yy}" width="{w:.1f}" height="{row_h - 8}" fill="{color}">'
                       f'<title>{escape(label)} {b}: {shares.get(b, 0) * 100:.1f}%</title></rect>')
            if w > 34:
                out.append(f'<text x="{cx + w / 2:.1f}" y="{yy + 15}" class="inbar" text-anchor="middle">'
                           f'{shares.get(b, 0) * 100:.0f}%</text>')
            cx += w
    out.append("</svg>")
    return "".join(out)
