# TEC/management/commands/create_contributions_report.py

from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from datetime import date
from collections import defaultdict, deque
import os
import re
import tempfile

from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import Q
from django.core.exceptions import FieldDoesNotExist

from TEC.models import Filer, Contribution, Contributor
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

from reportlab.lib.pagesizes import letter
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    Image as RLImage,
    PageBreak,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors

REPUBLICAN_BG = colors.HexColor("#FDE2E1")
REPUBLICAN_FG = colors.HexColor("#7A1F1F")

DEMOCRAT_BG = colors.HexColor("#E1EEFD")
DEMOCRAT_FG = colors.HexColor("#1F3B7A")

BILLIONAIRE_BG = colors.HexColor("#FFF1C2")
BILLIONAIRE_FG = colors.HexColor("#7A5B1F")


_PARENS_RE = re.compile(r"\s*\([^)]*\)\s*")


def strip_parentheticals(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    s = _PARENS_RE.sub(" ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def set_local_if_exists(cursor, name: str, value_sql: str):
    cursor.execute("SELECT 1 FROM pg_settings WHERE name = %s", [name])
    if cursor.fetchone():
        cursor.execute(f"SET LOCAL {name} = {value_sql};")


def qn(name: str) -> str:
    return connection.ops.quote_name(name)


def model_col(model, field_name: str) -> str:
    try:
        return model._meta.get_field(field_name).column
    except FieldDoesNotExist:
        raise RuntimeError(f"Model field not found: {model.__name__}.{field_name}")


class Command(BaseCommand):
    help = "Generate a PDF report summarizing contributions for a filer"

    def add_arguments(self, parser):
        parser.add_argument("filer_ident", type=str, help="Filer.filerIdent (PK)")
        parser.add_argument(
            "--out",
            type=str,
            default=None,
            help="Output .pdf path (default: reports/contrib_summary_<filerIdent>.pdf)",
        )
        parser.add_argument(
            "--top",
            type=int,
            default=10,
            help="Number of largest contributions to list (default: 10)",
        )

        parser.add_argument(
            "--year",
            type=int,
            default=None,
            help="Only include contributions with contribution_dt in this year (e.g., 2025).",
        )

        parser.add_argument(
            "--anonymous",
            action="store_true",
            help="Use 'Anonymous' as Prepared By and omit the donation disclaimer footer.",
        )

        parser.add_argument(
            "--notes",
            action="append",
            default=[],
            dest="notes",
            help='Optional notes flags. Use "FEC" and/or "INTERIM". Can be provided multiple times.',
        )
        parser.add_argument(
            "--note",
            action="append",
            default=[],
            dest="notes",
            help='Alias for --notes. Use "FEC" and/or "INTERIM". Can be provided multiple times.',
        )

        parser.add_argument(
            "--source",
            action="append",
            default=[],
            help='Optional extra source flags. Use "FEC" to add FEC as a source. Can be provided multiple times.',
        )

    def handle(self, *args, **options):
        filer_ident = (options["filer_ident"] or "").strip()
        out_path = options["out"]
        top_n = int(options["top"])

        year = options.get("year")
        if year is not None:
            try:
                year = int(year)
            except (TypeError, ValueError):
                self.stderr.write("Invalid --year value (must be a 4-digit year like 2025)")
                return
            if year < 1000 or year > 9999:
                self.stderr.write("Invalid --year value (must be a 4-digit year like 2025)")
                return
            year_start = date(year, 1, 1)
            year_end = date(year + 1, 1, 1)
        else:
            year_start = None
            year_end = None

        anonymous = bool(options.get("anonymous"))

        notes_raw = options.get("notes") or []
        if isinstance(notes_raw, str):
            notes_raw = [notes_raw]

        sources_raw = options.get("source") or []
        if isinstance(sources_raw, str):
            sources_raw = [sources_raw]

        def normalize_dedupe_preserve(seq):
            out = []
            seen = set()
            for v in seq:
                u = (v or "").strip().upper()
                if not u:
                    continue
                if u in seen:
                    continue
                seen.add(u)
                out.append(u)
            return out

        notes_list = normalize_dedupe_preserve(notes_raw)
        sources_list = normalize_dedupe_preserve(sources_raw)

        try:
            filer = Filer.objects.get(pk=filer_ident)
        except Filer.DoesNotExist:
            self.stderr.write(f"Filer not found: {filer_ident}")
            return

        monetary_sched_codes = ("A1", "AJ1", "AS1", "C1", "C3", "AL")
        non_monetary_sched_codes = ("A2", "A2SS", "AS2", "C2", "C4")
        all_contribution_sched_codes = monetary_sched_codes + non_monetary_sched_codes

        base_qs_all = Contribution.objects.filter(
            filer_id=filer_ident,
            contribution_amount__isnull=False,
            sched_form_type_cd__in=all_contribution_sched_codes,
        )

        if year_start is not None:
            base_qs_all = base_qs_all.filter(contribution_dt__gte=year_start, contribution_dt__lt=year_end)

        monetary_qs_base = base_qs_all.filter(sched_form_type_cd__in=monetary_sched_codes)
        non_monetary_qs_base = base_qs_all.filter(sched_form_type_cd__in=non_monetary_sched_codes)

        # DB table/column names (respect db_column)
        table_name = Contribution._meta.db_table
        filer_col = model_col(Contribution, "filer")          # likely "filerIdent"
        amount_col = model_col(Contribution, "contribution_amount")  # likely "contributionAmount"
        form_col = model_col(Contribution, "sched_form_type_cd")  # likely "schedFormTypeCd"
        dt_col = model_col(Contribution, "contribution_dt")  # likely "contributionDt"

        qt = qn(table_name)
        qf = qn(filer_col)
        qa = qn(amount_col)
        qsf = qn(form_col)
        qdt = qn(dt_col)


        monetary_codes = list(monetary_sched_codes)
        monetary_in_sql = ", ".join(["%s"] * len(monetary_codes))

        with connection.cursor() as cursor:
            # disable parallel plans (only if supported) to avoid /dev/shm issues
            set_local_if_exists(cursor, "max_parallel_workers_per_gather", "0")
            set_local_if_exists(cursor, "enable_parallel_append", "off")
            set_local_if_exists(cursor, "enable_parallel_hash", "off")

            cursor.execute(
                f"""
                SELECT
                    COUNT(*)::bigint AS total_count,
                    COALESCE(SUM(FLOOR({qa})), 0)::numeric AS total_amount,
                    COALESCE(AVG(FLOOR({qa})), 0)::numeric AS avg_amount,
                    COALESCE(
                        PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY FLOOR({qa})),
                        0
                    )::numeric AS median_amount
                FROM {qt}
                WHERE {qf} = %s
                  AND {qa} IS NOT NULL
                  AND {qsf} IN ({monetary_in_sql})
                  {f'AND {qdt} >= %s AND {qdt} < %s' if year_start is not None else ''}
                """,
                ([filer_ident] + monetary_codes + ([year_start, year_end] if year_start is not None else [])),
            )
            row = cursor.fetchone()

        monetary_count = int(row[0] or 0)
        total_amount = row[1] if row[1] is not None else Decimal("0")
        avg_amount = row[2] if row[2] is not None else Decimal("0")
        median_amount = row[3] if row[3] is not None else Decimal("0")

        non_monetary_count = int(non_monetary_qs_base.count())

        if monetary_count <= 0 and non_monetary_count <= 0:
            self.stdout.write(f"No contributions for filer {filer_ident}")
            return

        if monetary_count > 0:
            avg_amount = Decimal(avg_amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            median_amount = Decimal(median_amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        else:
            avg_amount = Decimal("0")
            median_amount = Decimal("0")

        with connection.cursor() as cursor:
            set_local_if_exists(cursor, "max_parallel_workers_per_gather", "0")
            set_local_if_exists(cursor, "enable_parallel_append", "off")
            set_local_if_exists(cursor, "enable_parallel_hash", "off")

            cursor.execute(
                f"""
                SELECT
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 1 AND 10) AS b1,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 11 AND 50) AS b2,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 51 AND 100) AS b3,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 101 AND 500) AS b4,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 501 AND 2000) AS b5,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) BETWEEN 2001 AND 9999) AS b6,
                    COUNT(*) FILTER (WHERE FLOOR({qa}) >= 10000) AS b7
                FROM {qt}
                WHERE {qf} = %s
                  AND {qa} IS NOT NULL
                  AND {qsf} IN ({monetary_in_sql})
                  {f'AND {qdt} >= %s AND {qdt} < %s' if year_start is not None else ''}
                """,
                ([filer_ident] + monetary_codes + ([year_start, year_end] if year_start is not None else [])),
            )
            b = cursor.fetchone()

        bucket_rows = [
            {"label": "$1–$10", "count": int(b[0] or 0)},
            {"label": "$11–$50", "count": int(b[1] or 0)},
            {"label": "$51–$100", "count": int(b[2] or 0)},
            {"label": "$101–$500", "count": int(b[3] or 0)},
            {"label": "$501–$2,000", "count": int(b[4] or 0)},
            {"label": "$2,001–$9,999", "count": int(b[5] or 0)},
            {"label": "Over $10,000", "count": int(b[6] or 0)},
        ]
        qs_monetary = monetary_qs_base.select_related("contributor")
        qs_non_monetary = non_monetary_qs_base.select_related("contributor")
        if hasattr(Contributor, "linked_filer"):
            qs_monetary = qs_monetary.select_related("contributor__linked_filer")
            qs_non_monetary = qs_non_monetary.select_related("contributor__linked_filer")

        def build_other_names_rep_map(contributor_ids):
            rep_map = {}
            rep_meta = {}

            if not contributor_ids:
                return rep_map, rep_meta

            through = Contributor.other_names.through
            fks = [
                f for f in through._meta.fields
                if getattr(f, "many_to_one", False) and getattr(f, "related_model", None) is Contributor
            ]
            if len(fks) != 2:
                raise RuntimeError("Could not introspect M2M through fields for Contributor.other_names")
            a_att = fks[0].attname
            b_att = fks[1].attname

            def _chunks(seq, n):
                for i in range(0, len(seq), n):
                    yield seq[i : i + n]

            visited = set(contributor_ids)
            frontier = set(contributor_ids)
            edges = []

            while frontier:
                batch = list(frontier)
                frontier = set()
                for chunk in _chunks(batch, 5000):
                    q = Q(**{f"{a_att}__in": chunk}) | Q(**{f"{b_att}__in": chunk})
                    for a_id, b_id in through.objects.filter(q).values_list(a_att, b_att):
                        if a_id == b_id:
                            continue
                        edges.append((a_id, b_id))
                        if a_id not in visited:
                            visited.add(a_id)
                            frontier.add(a_id)
                        if b_id not in visited:
                            visited.add(b_id)
                            frontier.add(b_id)

            adj = defaultdict(set)
            for a_id, b_id in edges:
                if a_id != b_id:
                    adj[a_id].add(b_id)
                    adj[b_id].add(a_id)
            for nid in visited:
                adj.setdefault(nid, set())

            contrib_qs = Contributor.objects.filter(id__in=visited)
            if hasattr(Contributor, "linked_filer"):
                contrib_qs = contrib_qs.select_related("linked_filer")
            id_to_obj = {c.id: c for c in contrib_qs}

            seen = set()
            for nid in visited:
                if nid in seen:
                    continue
                qd = deque([nid])
                seen.add(nid)
                comp = []
                while qd:
                    x = qd.popleft()
                    comp.append(x)
                    for y in adj.get(x, ()):
                        if y not in seen:
                            seen.add(y)
                            qd.append(y)

                rep = min(comp)
                sorted_comp = sorted(comp)

                primary_obj = None
                if len(sorted_comp) == 1:
                    primary_obj = id_to_obj.get(sorted_comp[0])
                else:
                    for cid in sorted_comp:
                        o = id_to_obj.get(cid)
                        if o is not None and bool(getattr(o, "primary_name", False)):
                            primary_obj = o
                            break

                    if primary_obj is None:
                        self.stdout.write("Select primary name for contributor group:")
                        for idx, cid in enumerate(sorted_comp, start=1):
                            o = id_to_obj.get(cid)
                            nm = (getattr(o, "canonical_name", None) or "Unknown") if o is not None else "Unknown"
                            self.stdout.write(f"  {idx}) {cid}	{nm}")
                        while True:
                            choice = input("Enter number: ").strip()
                            if not choice:
                                choice = "1"
                            if choice.isdigit():
                                n = int(choice)
                                if 1 <= n <= len(sorted_comp):
                                    primary_obj = id_to_obj.get(sorted_comp[n - 1])
                                if primary_obj is not None and not bool(getattr(primary_obj, "primary_name", False)):
                                    primary_obj.primary_name = True
                                    primary_obj.save(update_fields=["primary_name"])
                                    break

                name = getattr(primary_obj, "canonical_name", None) if primary_obj is not None else None
                linked_filer = getattr(primary_obj, "linked_filer", None) if primary_obj is not None else None
                if linked_filer is None:
                    for cid in comp:
                        o = id_to_obj.get(cid)
                        if o is None:
                            continue
                        lf = getattr(o, "linked_filer", None)
                        if lf is not None:
                            linked_filer = lf
                            break
                if not name:
                    o = id_to_obj.get(rep)
                    name = o.canonical_name if o else "Unknown"

                rep_meta[rep] = {
                    "name": name or "Unknown",
                    "contributor": primary_obj,
                    "linked_filer": linked_filer,
                }
                for cid in comp:
                    rep_map[cid] = rep

            return rep_map, rep_meta

        def combined_top_rows(qs, rep_map, rep_meta, limit):
            groups = {}
            for c in qs:
                if c.contributor_id is None:
                    key = ("UNKNOWN",)
                else:
                    key = rep_map.get(c.contributor_id, c.contributor_id)

                g = groups.get(key)
                if g is None:
                    if isinstance(key, tuple):
                        name = "Unknown"
                        contrib_obj = getattr(c, "contributor", None)
                        linked_filer = getattr(contrib_obj, "linked_filer", None) if contrib_obj else None
                    else:
                        meta = rep_meta.get(key) or {}
                        name = meta.get("name") or "Unknown"
                        contrib_obj = meta.get("contributor") or getattr(c, "contributor", None)
                        linked_filer = meta.get("linked_filer") or (getattr(contrib_obj, "linked_filer", None) if contrib_obj else None)

                    g = {
                        "name": name,
                        "contributor": contrib_obj,
                        "linked_filer": linked_filer,
                        "total": Decimal("0"),
                        "count": 0,
                        "dt": c.contribution_dt,
                    }
                    groups[key] = g

                amt = c.contribution_amount or Decimal("0")
                g["total"] += amt
                g["count"] += 1
                if g["dt"] is None and c.contribution_dt is not None:
                    g["dt"] = c.contribution_dt

            rows = list(groups.values())
            rows.sort(key=lambda r: (r["total"] or Decimal("0"), r["count"]), reverse=True)
            return rows[:limit]

        donor_ids = list(
            base_qs_all.exclude(contributor_id__isnull=True)
            .values_list("contributor_id", flat=True)
            .distinct()
        )
        rep_map, rep_meta = build_other_names_rep_map(donor_ids)

        top_monetary_rows = combined_top_rows(qs_monetary, rep_map, rep_meta, top_n)
        top_non_monetary_rows = combined_top_rows(qs_non_monetary, rep_map, rep_meta, top_n)

        tick_labels = [
            r"\$1–10",
            r"\$11–50",
            r"\$51–100",
            r"\$101–500",
            r"\$501–2,000",
            r"\$2,001–9,999",
            r">\$ 10,000",
        ]
        counts = [br["count"] for br in bucket_rows]

        fig, ax = plt.subplots(figsize=(6, 4), constrained_layout=True)
        x = list(range(len(tick_labels)))
        bars = ax.bar(x, counts, linewidth=0.6, color="green")

        ax.set_xticks(x)
        ax.set_xticklabels(tick_labels, rotation=35, ha="right")
        ax.set_xlabel("Contribution Amount ($)", labelpad=6)
        ax.set_ylabel("Number of Contributions", labelpad=6)
        ax.set_title("Number of Contributions by Dollar Amount", pad=10)

        ax.grid(True, axis="y", linewidth=0.5, alpha=0.25)
        ax.set_axisbelow(True)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))

        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        ymax = max(counts) if counts else 0
        ax.set_ylim(0, ymax * 1.15 if ymax else 1)

        for rect, c in zip(bars, counts):
            ax.annotate(
                str(c),
                (rect.get_x() + rect.get_width() / 2, rect.get_height()),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=9,
            )

        tmpfile = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        tmp_path = tmpfile.name
        tmpfile.close()
        fig.savefig(tmp_path, dpi=200)
        plt.close(fig)

        entity_name = strip_parentheticals(filer.filer_name)
        entity_ident = filer.filer_ident
        today = date.today().strftime("%Y-%m-%d")

        if not out_path:

            def _safe(s: str) -> str:
                s = s or ""
                return "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in s)

            raw_name = strip_parentheticals(entity_name).strip()
            if "," in raw_name:
                last, rest = raw_name.split(",", 1)
                sortable_name = f"{last.strip()}_{rest.strip()}"
            else:
                sortable_name = raw_name

            safe_sortable = _safe(strip_parentheticals(sortable_name))
            filename = f"{safe_sortable}_{filer_ident}_contrib_summary.pdf"

            reports_dir = "reports"
            os.makedirs(reports_dir, exist_ok=True)
            out_path = os.path.join(reports_dir, filename)

        doc = SimpleDocTemplate(
            out_path,
            pagesize=letter,
            leftMargin=0.75 * inch,
            rightMargin=0.75 * inch,
            topMargin=0.75 * inch,
            bottomMargin=0.75 * inch,
        )

        styles = getSampleStyleSheet()

        normal = styles["Normal"]
        normal.fontSize = 12
        normal.leading = 14

        title_style = styles["Title"]
        title_style.fontSize = 20
        title_style.leading = 24

        section_header = ParagraphStyle(
            "SectionHeader",
            parent=normal,
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=16,
            spaceBefore=10,
            spaceAfter=6,
        )

        interim_style = ParagraphStyle(
            "InterimNote",
            parent=normal,
            textColor=colors.red,
            fontName="Helvetica-Bold",
        )

        invisible_style = ParagraphStyle(
            "InvisibleFooter",
            parent=normal,
            textColor=colors.white,
            fontSize=1,
            leading=1,
        )

        donation_style = ParagraphStyle(
            "DonationFooter",
            parent=normal,
            fontSize=10,
            leading=12,
            textColor=colors.grey,
            spaceBefore=6,
        )

        table_cell = ParagraphStyle(
            "TableCell",
            parent=normal,
            fontSize=11,
            leading=13,
            wordWrap="CJK",
        )
        table_hdr = ParagraphStyle(
            "TableHeader",
            parent=table_cell,
            fontName="Helvetica-Bold",
        )

        divider = "_" * 73

        elements = []

        elements.append(Paragraph("CAMPAIGN CONTRIBUTION SUMMARY REPORT", title_style))
        elements.append(Spacer(1, 14))

        prepared_by_name = "Anonymous" if anonymous else "David V Bryan"

        info_text = (
            f"<b>Entity:</b> {entity_name}<br/>"
            f"<b>Filer ID:</b> {entity_ident}<br/>"
            f"<b>Prepared By:</b> {prepared_by_name}<br/>"
            f"<b>Date Generated:</b> {today}"
        )
        elements.append(Paragraph(info_text, normal))
        elements.append(Spacer(1, 12))

        elements.append(Paragraph(divider, normal))
        elements.append(Spacer(1, 10))

        elements.append(Paragraph("Overview", section_header))
        elements.append(Spacer(1, 6))

        def _money_int(d: Decimal) -> int:
            d = d or Decimal("0")
            return int(Decimal(d).quantize(Decimal("1"), rounding=ROUND_DOWN))

        overview_rows = [
            [Paragraph("<b>Monetary Contributions (count)</b>", table_cell), Paragraph(f"<b>{monetary_count:,}</b>", table_cell)],
            [Paragraph("<b>Monetary Amount Received</b>", table_cell), Paragraph(f"<b>${_money_int(total_amount):,}</b>", table_cell)],
            [Paragraph("<b>Average Monetary Contribution</b>", table_cell), Paragraph(f"<b>${_money_int(avg_amount):,}</b>", table_cell)],
            [Paragraph("<b>Median Monetary Contribution</b>", table_cell), Paragraph(f"<b>${_money_int(median_amount):,}</b>", table_cell)],
            [Paragraph("<b>Non-Monetary Contributions (count)</b>", table_cell), Paragraph(f"<b>{non_monetary_count:,}</b>", table_cell)],
        ]

        t_over = Table(overview_rows, colWidths=[doc.width * 0.62, doc.width * 0.38])
        t_over.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("BOX", (0, 0), (-1, -1), 0.25, colors.grey),
                ]
            )
        )
        elements.append(t_over)

        elements.append(Spacer(1, 12))
        elements.append(Paragraph(divider, normal))
        elements.append(Spacer(1, 10))
        elements.append(Paragraph(f"Top Monetary Contributors to {entity_name}", section_header))
        elements.append(Spacer(1, 6))

        amount_col_width = 1.0 * inch
        date_col_width = 1.5 * inch
        middle_col_width = max(doc.width - (amount_col_width + date_col_width), 3.0 * inch)

        def append_top_table(rows):
            table_data = [
                [
                    Paragraph("Amount", table_hdr),
                    Paragraph("Contributor", table_hdr),
                    Paragraph("Contribution Date", table_hdr),
                ]
            ]

            republican_rows = []
            democrat_rows = []
            billionaire_rows = []

            for r in rows:
                amt_int = int((r["total"] or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_DOWN))

                if r["count"] == 1:
                    dt = r["dt"].strftime("%Y-%m-%d") if r["dt"] else ""
                else:
                    dt = f'{r["count"]} donations'

                row_idx = len(table_data)

                c_contrib = r.get("contributor")
                lf = r.get("linked_filer")
                is_rep = bool(getattr(c_contrib, "republican", False)) or bool(getattr(lf, "republican", False))
                is_dem = bool(getattr(c_contrib, "democrat", False)) or bool(getattr(lf, "democrat", False))
                is_bil = bool(getattr(c_contrib, "billionaire", False)) or bool(getattr(lf, "billionaire", False))

                if is_rep:
                    republican_rows.append(row_idx)
                if is_dem:
                    democrat_rows.append(row_idx)
                if is_bil:
                    billionaire_rows.append(row_idx)

                table_data.append(
                    [
                        Paragraph(f"${amt_int:,}", table_cell),
                        Paragraph(r["name"], table_cell),
                        Paragraph(dt, table_cell),
                    ]
                )

            if len(table_data) == 1:
                elements.append(Paragraph("No matching contributions found.", normal))
                elements.append(Spacer(1, 6))
                return

            t = Table(
                table_data,
                colWidths=[amount_col_width, middle_col_width, date_col_width],
                repeatRows=1,
            )
            table_styles = [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("ALIGN", (0, 0), (0, -1), "RIGHT"),
                ("ALIGN", (2, 1), (2, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("BOX", (0, 0), (-1, -1), 0.25, colors.grey),
            ]
            row_to_style = {}
            for rr in democrat_rows:
                row_to_style[rr] = (DEMOCRAT_BG, DEMOCRAT_FG)
            for rr in republican_rows:
                row_to_style[rr] = (REPUBLICAN_BG, REPUBLICAN_FG)
            for rr in billionaire_rows:
                row_to_style[rr] = (BILLIONAIRE_BG, BILLIONAIRE_FG)
            for rr, (bg, fg) in row_to_style.items():
                table_styles.extend(
                    [
                        ("BACKGROUND", (1, rr), (1, rr), bg),
                        ("TEXTCOLOR", (1, rr), (1, rr), fg),
                    ]
                )

            t.setStyle(TableStyle(table_styles))
            elements.append(t)

        append_top_table(top_monetary_rows)

        elements.append(PageBreak())

        elements.append(Paragraph(f"Top Non-Monetary Contributors to {entity_name}", section_header))
        elements.append(Spacer(1, 6))
        append_top_table(top_non_monetary_rows)

        elements.append(PageBreak())

        elements.append(Paragraph("Contribution Amount Distribution", section_header))
        elements.append(Spacer(1, 6))

        dist_explain = (
            "This chart groups contributions into dollar ranges and shows how many contributions fall in each range. "
            "It helps you see whether the filer's support comes mostly from smaller or larger contributions."
        )
        elements.append(Paragraph(dist_explain, normal))
        elements.append(Spacer(1, 10))

        elements.append(RLImage(tmp_path, width=6 * inch, height=4 * inch))
        elements.append(Spacer(1, 12))

        total_line = f"Total: <b>{monetary_count} monetary contributions, ${int(Decimal(total_amount)):,} received.</b>"
        elements.append(Paragraph(total_line, normal))
        elements.append(Spacer(1, 10))

        if notes_list:
            elements.append(Paragraph(divider, normal))
            elements.append(Spacer(1, 8))
            elements.append(Paragraph("Notes", section_header))
            elements.append(Spacer(1, 4))

            idx = 1
            for note_flag in notes_list:
                if note_flag == "FEC":
                    text = (
                        f"{idx}. This report includes only Texas state-level campaign finance "
                        f"records from TEC. Federal contributions reported to the FEC are not "
                        f"included and federal election data here should be treated as incomplete."
                    )
                    elements.append(Paragraph(text, normal))
                    elements.append(Spacer(1, 4))
                    idx += 1
                elif note_flag == "INTERIM":
                    text = f"{idx}. Interim Copy. Updated Campaign Finance data will be available after January 15th."
                    elements.append(Paragraph(text, interim_style))
                    elements.append(Spacer(1, 4))
                    idx += 1

            elements.append(Spacer(1, 6))

        elements.append(Paragraph(divider, normal))
        elements.append(Spacer(1, 6))

        source_lines = ["Texas Ethics Commission (TEC) campaign finance database"]
        if "FEC" in sources_list:
            source_lines.append("Federal Election Commission (FEC) data")
        source_text = "<b>Sources:</b><br/>" + "<br/>".join(source_lines)
        elements.append(Paragraph(source_text, normal))

        if not anonymous:
            elements.append(Spacer(1, 10))
            elements.append(Paragraph('If you find this information helpful, please consider a small donation to Bexar County Young Democrats.', donation_style))


        flags_text = (
            f"FLAGS filer_ident={filer_ident}; "
            f"top={top_n}; "
            f"year={year if year is not None else 'ALL'}; "
            f"notes={','.join(notes_list) if notes_list else 'NONE'}; "
            f"sources={','.join(['TEC'] + sources_list) if sources_list else 'TEC'}"
        )
        elements.append(Spacer(1, 2))
        elements.append(Paragraph(flags_text, invisible_style))

        doc.build(elements)

        try:
            os.remove(tmp_path)
        except OSError:
            pass

        self.stdout.write(f"Saved report to {out_path}")
