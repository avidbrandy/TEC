from __future__ import annotations

import csv
import io
import os
import re
from decimal import Decimal
from typing import Dict, List, Tuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Max, Min, Sum

from ...models import Expenditure, Filer

# Matplotlib must run headless in management commands.
import matplotlib
matplotlib.use("Agg")  # noqa: E402

import numpy as np  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import HRFlowable, Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib import colors


def _load_category_map(path: str) -> Dict[str, str]:
    if not path:
        return {}
    if not os.path.exists(path):
        raise CommandError(f"Category map CSV not found: {path}")

    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        rows = list(reader)

    if not rows:
        return {}

    header = [c.strip() for c in rows[0]]

    def find_col(name: str) -> int | None:
        for i, h in enumerate(header):
            if h == name:
                return i
        return None

    code_i = find_col("expendCategoryCodeValue")
    label_i = find_col("expendCategoryCodeLabel")
    start = 1 if (code_i is not None and label_i is not None) else 0

    if code_i is None:
        code_i = 1 if len(rows[0]) > 1 else 0
    if label_i is None:
        label_i = 2 if len(rows[0]) > 2 else (1 if len(rows[0]) > 1 else 0)

    out: Dict[str, str] = {}
    for r in rows[start:]:
        if len(r) <= max(code_i, label_i):
            continue
        code = (r[code_i] or "").strip()
        label = (r[label_i] or "").strip()
        if code and label:
            out[code] = label
    return out


_PARENS_RE = re.compile(r"\s*\([^)]*\)\s*")


def _strip_parenthetical(s: str) -> str:
    s = (s or "").strip()
    s = _PARENS_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _fmt_money_whole(x: Decimal) -> str:
    # Whole dollars only (no cents). Round half-up to nearest dollar.
    if x is None:
        x = Decimal("0")
    q = x.quantize(Decimal("1"))
    return f"${q:,.0f}"


def _short_label(s: str, limit: int = 55) -> str:
    s = (s or "").strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip() + "…"


def _safe_filename_component(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^A-Za-z0-9._ -]+", "", s)
    s = s.strip(" ._-")
    s = s.replace(" ", "_")
    return s or "filer"


def _spread_ys(items: List[Tuple[int, float]], min_gap: float, lo: float, hi: float) -> Dict[int, float]:
    if not items:
        return {}

    ys = [y for _, y in items]
    ys[0] = max(ys[0], lo)
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + min_gap)

    overflow = ys[-1] - hi
    if overflow > 0:
        for i in range(len(ys)):
            ys[i] -= overflow
        ys[-1] = min(ys[-1], hi)
        for i in range(len(ys) - 2, -1, -1):
            ys[i] = min(ys[i], ys[i + 1] - min_gap)
        if ys[0] < lo:
            shift = lo - ys[0]
            for i in range(len(ys)):
                ys[i] += shift

    return {items[i][0]: ys[i] for i in range(len(items))}


class Command(BaseCommand):
    help = "Create a PDF report (pie chart + table) of Expenditures by category for a filer."

    def add_arguments(self, parser):
        parser.add_argument("filer_ident", type=str, help="Filer.filer_ident")
        parser.add_argument(
            "--out",
            dest="out_path",
            type=str,
            default="",
            help="Output PDF path (default: <BASE_DIR>/reports/{Filer.filer_name}_expenditures.pdf)",
        )
        parser.add_argument(
            "--cat-map",
            dest="cat_map_path",
            type=str,
            default="",
            help="Path to expn_catg.csv (default: <BASE_DIR>/expn_catg.csv if present)",
        )
        parser.add_argument(
            "--top",
            dest="top_n",
            type=int,
            default=12,
            help="Number of top categories to show before collapsing remainder into 'Other' (default: 12)",
        )
        parser.add_argument(
            "--small-slice-pct",
            dest="small_slice_pct",
            type=float,
            default=4.0,
            help="Percent threshold to place slice labels outside with leader lines (default: 4.0)",
        )

    def handle(self, *args, **opts):
        filer_ident: str = opts["filer_ident"]
        out_path: str = (opts.get("out_path") or "").strip()
        cat_map_path: str = (opts.get("cat_map_path") or "").strip()
        top_n: int = int(opts.get("top_n") or 12)
        small_slice_pct: float = float(opts.get("small_slice_pct") or 4.0)

        try:
            filer = Filer.objects.get(pk=filer_ident)
        except Filer.DoesNotExist as e:
            raise CommandError(f"Filer not found: {filer_ident}") from e

        if not cat_map_path:
            candidate = os.path.join(getattr(settings, "BASE_DIR", os.getcwd()), "expn_catg.csv")
            if os.path.exists(candidate):
                cat_map_path = candidate

        cat_map = _load_category_map(cat_map_path) if cat_map_path else {}

        qs = Expenditure.objects.filter(filer_id=filer_ident).exclude(expend_amount__isnull=True)

        stats = qs.aggregate(
            n=Count("id"),
            total=Sum("expend_amount"),
            min_dt=Min("expend_dt"),
            max_dt=Max("expend_dt"),
        )
        n = int(stats["n"] or 0)
        total = stats["total"] or Decimal("0")

        if n == 0 or total == 0:
            raise CommandError(f"No (non-null) expenditure amounts found for filer {filer_ident}")

        raw = (
            qs.values("expend_cat_cd", "expend_cat_descr")
            .annotate(total=Sum("expend_amount"), n=Count("id"))
            .order_by("-total")
        )

        by_label: Dict[str, Tuple[Decimal, int]] = {}
        for r in raw:
            code = (r.get("expend_cat_cd") or "").strip()
            descr = (r.get("expend_cat_descr") or "").strip()
            label = cat_map.get(code) or descr or code or "Uncategorized"
            amt = r.get("total") or Decimal("0")
            cnt = int(r.get("n") or 0)
            prev_amt, prev_cnt = by_label.get(label, (Decimal("0"), 0))
            by_label[label] = (prev_amt + amt, prev_cnt + cnt)

        items: List[Tuple[str, Decimal, int]] = sorted(
            [(k, v[0], v[1]) for k, v in by_label.items()],
            key=lambda t: t[1],
            reverse=True,
        )

        if top_n < 1:
            top_n = len(items)

        shown = items[:top_n]
        remainder = items[top_n:]
        if remainder:
            other_amt = sum((x[1] for x in remainder), Decimal("0"))
            other_cnt = sum((x[2] for x in remainder), 0)
            shown.append(("Other", other_amt, other_cnt))

        labels_full = [x[0] for x in shown]
        labels = [_short_label(x[0]) for x in shown]
        amounts = [x[1] for x in shown]
        pct_vals = [float((a / total) * Decimal("100")) for a in amounts]

        # Pie chart
        fig, ax = plt.subplots(figsize=(9.0, 9.0), constrained_layout=True)
        cmap = plt.cm.viridis
        colors_list = cmap(np.linspace(0.15, 0.85, len(amounts)))

        pie_radius = 0.98
        wedges, _ = ax.pie(
            amounts,
            labels=None,
            startangle=90,
            counterclock=False,
            colors=colors_list,
            radius=pie_radius,
            wedgeprops=dict(linewidth=0.7, edgecolor="white"),
        )

        for w, pct, lbl in zip(wedges, pct_vals, labels):
            if pct < small_slice_pct:
                continue
            ang = (w.theta2 + w.theta1) / 2.0
            x = np.cos(np.deg2rad(ang))
            y = np.sin(np.deg2rad(ang))
            ax.text(
                0.60 * x,
                0.60 * y,
                f"{lbl}\n{pct:.1f}%",
                ha="center",
                va="center",
                fontsize=10,
                color="white",
                weight="bold",
            )

        small = []
        for i, (w, pct, lbl_full) in enumerate(zip(wedges, pct_vals, labels_full)):
            if pct >= small_slice_pct:
                continue
            ang = (w.theta2 + w.theta1) / 2.0
            x = float(np.cos(np.deg2rad(ang)))
            y = float(np.sin(np.deg2rad(ang)))
            side = 1 if x >= 0 else -1
            small.append((i, side, x, y, pct, lbl_full))

        left_items = sorted([(i, y) for (i, side, _, y, _, _) in small if side < 0], key=lambda t: t[1])
        right_items = sorted([(i, y) for (i, side, _, y, _, _) in small if side > 0], key=lambda t: t[1])

        y_map = {}
        y_map.update(_spread_ys(left_items, min_gap=0.090, lo=-1.05, hi=1.05))
        y_map.update(_spread_ys(right_items, min_gap=0.090, lo=-1.05, hi=1.05))

        for i, side, x, y, pct, lbl_full in small:
            ha = "left" if side > 0 else "right"
            y2 = y_map.get(i, y)
            ax.annotate(
                f"{_short_label(lbl_full, 60)} ({pct:.1f}%)",
                xy=(pie_radius * x, pie_radius * y),
                xytext=(1.22 * side, 1.22 * y2),
                ha=ha,
                va="center",
                fontsize=10,
                arrowprops=dict(arrowstyle="-", color="#555555", lw=0.8, shrinkA=0, shrinkB=0),
                bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#DDDDDD", lw=0.8),
            )

        ax.set_title("Expenditures by Category", fontsize=15, weight="bold")
        ax.set_aspect("equal")

        chart_buf = io.BytesIO()
        fig.savefig(chart_buf, format="png", dpi=240, bbox_inches="tight")
        plt.close(fig)
        chart_buf.seek(0)

        # Output path
        filer_name_raw = (getattr(filer, "filer_name", "") or "").strip()
        filer_name_clean = _strip_parenthetical(filer_name_raw)
        if not out_path:
            reports_dir = os.path.join(getattr(settings, "BASE_DIR", os.getcwd()), "reports")
            os.makedirs(reports_dir, exist_ok=True)
            safe_name = _safe_filename_component(filer_name_clean) if filer_name_clean else _safe_filename_component(filer_ident)
            out_path = os.path.join(reports_dir, f"{safe_name}_expenditures.pdf")
        else:
            out_dir = os.path.dirname(out_path)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)

        styles = getSampleStyleSheet()
        styles["Title"].fontSize = 20
        styles["Title"].leading = 24

        # Increase all non-title text slightly
        styles["Normal"].fontSize = 11
        styles["Normal"].leading = 13
        styles["Heading2"].fontSize = 13
        styles["Heading2"].leading = 16
        styles["Heading2"].spaceBefore = 10
        styles["Heading2"].spaceAfter = 6

        def p(text: str):
            return Paragraph(text, styles["Normal"])

        story = []

        title_name = filer_name_clean or filer_ident
        story.append(Paragraph(f"{title_name} Expenditure Report", styles["Title"]))
        story.append(Spacer(1, 0.12 * inch))

        story.append(Paragraph("Overview", styles["Heading2"]))

        min_dt = stats["min_dt"]
        max_dt = stats["max_dt"]
        date_line = "Date range: "
        if min_dt and max_dt:
            date_line += f"{min_dt} to {max_dt}"
        elif min_dt:
            date_line += f"from {min_dt}"
        elif max_dt:
            date_line += f"through {max_dt}"
        else:
            date_line += "n/a"

        story.append(p(f"<b>Filer:</b> {filer_ident}" + (f" — {filer_name_clean}" if filer_name_clean else "")))
        story.append(p(f"<b>Total expenditures:</b> {_fmt_money_whole(total)}"))
        story.append(p(f"<b>Number of expenditures:</b> {n}"))
        story.append(p(f"<b>{date_line.split(':',1)[0]}:</b> {date_line.split(':',1)[1].strip()}" if ":" in date_line else f"<b>Date range:</b> {date_line}"))
        story.append(Spacer(1, 0.12 * inch))

        story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#222222"), spaceBefore=6, spaceAfter=12))

        chart_side = 7.10 * inch
        story.append(Image(chart_buf, width=chart_side, height=chart_side))
        story.append(PageBreak())

        story.append(Paragraph("Category Breakdown", styles["Heading2"]))
        story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#222222"), spaceBefore=6, spaceAfter=10))

        table_data = [["Category", "Amount", "Percent", "Count"]]
        for label, amt, cnt in shown:
            pct = (amt / total) * Decimal("100")
            table_data.append([_short_label(label, 80), _fmt_money_whole(amt), f"{pct.quantize(Decimal('0.1'))}%", str(cnt)])

        tbl = Table(table_data, colWidths=[3.85 * inch, 1.25 * inch, 0.9 * inch, 0.6 * inch], repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, 0), 11),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
                    ("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor("#111827")),
                    ("FONTSIZE", (0, 1), (-1, -1), 10),
                    ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.whitesmoke, colors.HexColor("#F3F4F6")]),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(tbl)

        doc = SimpleDocTemplate(
            out_path,
            pagesize=letter,
            leftMargin=36,
            rightMargin=36,
            topMargin=36,
            bottomMargin=36,
            title=f"{title_name} Expenditure Report",
        )
        doc.build(story)

        self.stdout.write(out_path)
