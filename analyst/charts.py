"""Chart spec from the SHAPE of the result (deterministic, no LLM) and a PNG for Telegram.

    1 row                      -> no chart (the number is the answer: a stat, not a plot)
    date/month + number        -> line (change over time)
    label + number, 2..25 rows -> horizontal bar, sorted (magnitude by category)
Single series, one hue (#257de0), thin marks, recessive grid, one y axis, values labelled on bars.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

from analyst.config import runs_dir

BLUE, TEXT, MUTED, GRID = "#257de0", "#191919", "#666666", "#e6e6e6"


def _is_num(v) -> bool:
    return isinstance(v, int | float | Decimal) and not isinstance(v, bool)


def chart_spec(columns: list[str], rows: list[tuple], title: str = "") -> dict | None:
    if len(rows) < 2 or len(rows) > 25 or not columns:
        return None
    num_cols = [i for i in range(len(columns)) if all(_is_num(r[i]) or r[i] is None for r in rows)]
    if not num_cols:
        return None
    y = num_cols[-1] if len(num_cols) > 1 and num_cols[0] == 0 else num_cols[0]
    time_cols = [i for i in range(len(columns)) if all(isinstance(r[i], dt.date | dt.datetime) for r in rows)]
    if time_cols:
        return {"type": "line", "x": time_cols[0], "y": y, "x_label": columns[time_cols[0]],
                "y_label": columns[y], "title": title}
    labels = [i for i in range(len(columns)) if i not in num_cols]
    if not labels:
        return None
    return {"type": "bar", "x": labels[0], "y": y, "x_label": columns[labels[0]], "y_label": columns[y],
            "title": title}


def render_png(spec: dict, rows: list[tuple], folder: Path | None = None) -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    folder = folder or runs_dir() / "charts"
    folder.mkdir(parents=True, exist_ok=True)
    chart_id = uuid.uuid4().hex[:12]
    data = [(r[spec["x"]], float(r[spec["y"]] or 0)) for r in rows]
    fig, ax = plt.subplots(figsize=(7, 4), dpi=150)
    if spec["type"] == "line":
        data.sort(key=lambda p: p[0])
        ax.plot([p[0] for p in data], [p[1] for p in data], color=BLUE, linewidth=2, marker="o", markersize=4)
        fig.autofmt_xdate()
    else:
        data.sort(key=lambda p: p[1])
        labels = [str(p[0])[:28] for p in data]
        bars = ax.barh(labels, [p[1] for p in data], color=BLUE, height=0.6)
        ax.bar_label(bars, labels=[f"{p[1]:,.4g}" for p in data], padding=3, color=TEXT, fontsize=8)
        ax.margins(x=0.15)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.grid(axis="x" if spec["type"] == "bar" else "y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.set_xlabel(spec["y_label"] if spec["type"] == "bar" else spec["x_label"], color=MUTED, fontsize=9)
    if spec.get("title"):
        ax.set_title(spec["title"][:90], color=TEXT, fontsize=10, loc="left")
    fig.tight_layout()
    path = folder / f"{chart_id}.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return chart_id
