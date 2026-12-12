"""Render a two-offer cost comparison from numeric inputs. No authored code is run."""

from __future__ import annotations

from html import escape
import json
from decimal import Decimal, ROUND_HALF_UP
import math
import re

MARKER = re.compile(r"^<!--\s*compare-cost\s+(\{.*\})\s*-->$")


def amount(row, x):
    return row[1] + max(0, x - row[2]) * row[3]


def crossings(rows, lo, hi):
    """Find changes in the cheaper offer, excluding shared free tiers."""
    points = sorted({lo, hi, *(r[2] for r in rows if lo < r[2] < hi)})

    def diff(x):
        return amount(rows[0], x) - amount(rows[1], x)

    roots = []
    for i, (a, b) in enumerate(zip(points, points[1:])):
        x, y = diff(a), diff(b)
        if x * y < 0:
            roots.append(a + (b - a) * (-x / (y - x)))
        elif i and x == 0 and diff(points[i - 1]) * y < 0:
            roots.append(a)
    return roots


def render_comparison(raw):
    data = json.loads(raw)

    def number(x):
        return type(x) in (int, float) and math.isfinite(x) and x >= 0

    def label(s):
        return isinstance(s, str) and bool(s.strip())

    if not isinstance(data, dict) or not all(
        label(data.get(k)) for k in ("title", "unit", "currency", "source")
    ):
        raise ValueError("compare-cost needs a title, unit, currency and source")
    span, rows = data.get("range"), data.get("offers")
    if not isinstance(span, list) or len(span) != 4 or not all(map(number, span)):
        raise ValueError("compare-cost range must give min, max, step, default")
    lo, hi, step, initial = span
    if not (0 <= lo <= initial <= hi and lo < hi and 0 < step <= hi - lo):
        raise ValueError("compare-cost range or default is invalid")
    if not all(
        math.isclose((v - lo) / step, round((v - lo) / step), abs_tol=1e-8) for v in (hi, initial)
    ):
        raise ValueError("compare-cost range must align to the step")
    if (
        not isinstance(rows, list)
        or len(rows) != 2
        or not all(
            isinstance(r, list) and len(r) == 4 and label(r[0]) and all(map(number, r[1:]))
            for r in rows
        )
        or rows[0][0] == rows[1][0]
    ):
        raise ValueError("compare-cost needs two distinct [name, fixed, included, rate] offers")
    title, unit, currency, source = (escape(data[k]) for k in ("title", "unit", "currency", "source"))
    names = [escape(r[0]) for r in rows]
    cap = max(amount(r, hi) for r in rows)
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError("compare-cost needs finite positive costs")
    roots = crossings(rows, lo, hi)
    digits = data.get("digits", 4 if cap < 1 else 2)
    if type(digits) is not int or not 0 <= digits <= 8:
        raise ValueError("compare-cost digits must be an integer from 0 to 8")

    def fmt(v):
        if abs(v) >= 1e6:
            return f"{v:.3g}"
        if 0 < abs(v) < 0.01:
            return f"{v:.3g}"
        return f"{v:,.2f}".rstrip("0").rstrip(".")

    def price(v):
        step = Decimal(1).scaleb(-digits)
        return f"{Decimal(str(v)).quantize(step, rounding=ROUND_HALF_UP):,.{digits}f}"

    def x(v):
        return 112 + 456 * (v - lo) / (hi - lo)

    def y(v):
        return 193 - 166 * v / cap

    plot = []
    for f in (0, 0.5, 1):
        v = cap * f
        plot.append(
            f'<path class="grid-line" d="M112 {y(v)}h456"/><text x="103" y="{y(v) + 5}" text-anchor="end">{fmt(v)}</text>'
        )
    for v in (lo, (lo + hi) / 2, hi):
        plot.append(f'<text x="{x(v)}" y="220" text-anchor="middle">{fmt(v)}</text>')
    for root in roots:
        plot.append(f'<path class="cut" d="M{x(root)} 24V193"/>')
    result = []
    inputs = []
    for i, r in enumerate(rows):
        pts = sorted({lo, hi, max(lo, min(hi, r[2]))})
        coords = " ".join(f"{x(v):.3f},{y(amount(r, v)):.3f}" for v in pts)
        plot.append(f'<polyline class="series s{i}" points="{coords}"/>')
        result.append(f'<span class="offer s{i}">{names[i]} <b>{price(amount(r, initial))}</b></span>')
        fixed = f"固定费 {r[1]:,} {currency}" if r[1] else ""
        tier = f"含 {r[2]:,} {unit}，超出" if r[2] else ""
        rate = f"{tier}每{unit} {r[3]:,} {currency}" if r[3] else ""
        inputs.append(
            names[i] + "　" + "，".join(v for v in (fixed, rate) if v)
            if fixed or rate
            else names[i] + "　免费"
        )
    change = "、".join(fmt(v) for v in roots)
    note = (
        f"用量跨过 {change} {unit} 时，更省钱的方案随之切换。" if change else "所选区间内没有价格反转。"
    )
    encoded = escape(
        json.dumps(
            dict(offers=rows, unit=data["unit"], currency=data["currency"], digits=digits),
            ensure_ascii=False,
        ),
        quote=True,
    )
    return (
        f'<figure class="comparison" data-cost="{encoded}"><figcaption>{title}</figcaption>'
        f'<div class="plot-units">{currency} / 总费用</div>'
        f'<svg viewBox="0 0 640 234" role="img" aria-label="{title}。{note}">{"".join(plot)}'
        f'<path class="cursor" d="M{x(initial)} 20V193"/></svg>'
        f'<div class="cost-results">{"".join(result)}</div>'
        f'<div class="adjust"><label><input type="range" aria-label="调整用量（{unit}）" min="{lo}" max="{hi}" step="{step}" value="{initial}">'
        f'<output>{initial} {unit}</output></label><button type="button">还原</button></div>'
        f'<div class="delta" aria-live="polite">图示用量 {initial} {unit}</div><p class="boundary">{note}</p>'
        f'<div class="cost-note">{"<br>".join(inputs)}<br>{source}</div></figure>'
    )
