# TEC/management/commands/create_pac_report.py

from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from datetime import date
from collections import defaultdict, deque
import os
import re
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Sum, Avg, Q
from django.core.exceptions import FieldDoesNotExist

from TEC.models import Filer, Contribution, Contributor
from reportlab.lib.pagesizes import letter
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    PageBreak,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors

# Professional highlight palette
BAD_GUY_BG = colors.HexColor("#F8D7DA")
BAD_GUY_FG = colors.HexColor("#842029")
DEMOCRAT_BG = colors.HexColor("#DDEBFF")
DEMOCRAT_FG = colors.HexColor("#0B3D91")
REPUBLICAN_BG = colors.HexColor("#FDE2E1")
REPUBLICAN_FG = colors.HexColor("#7A1F1F")
BILLIONAIRE_BG = colors.HexColor("#FFF3CD")
BILLIONAIRE_FG = colors.HexColor("#664D03")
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
    help = "Generate a PDF report summarizing PAC contributions (to and by) for a filer"

    def add_arguments(self, parser):
        parser.add_argument("filer_ident", type=str, help="Filer.filerIdent (PK)")
        parser.add_argument(
            "--out",
            type=str,
            default=None,
            help="Output .pdf path (default: reports/<name>_<filerIdent>_pac_summary.pdf)",
        )
        parser.add_argument(
            "--top",
            type=int,
            default=10,
            help="Number of largest contributions to list (default: 10)",
        )

        parser.add_argument(
            "--threshold",
            type=int,
            default=10000,
            help="Minimum total amount to include in the 'Contributions BY ... over $X' table (default: 10000)",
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

        parser.add_argument(
            "--donor",
            action="store_true",
            default=False,
            help="Donor mode: replace PAC wording with Donor and omit incoming-funder sections",
        )

    def handle(self, *args, **options):
        filer_ident = (options["filer_ident"] or "").strip()
        out_path = options["out"]
        top_n = int(options["top"])
        threshold = int(options.get("threshold") or 10000)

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

        donor_mode = bool(options.get("donor"))

        try:
            filer = Filer.objects.get(pk=filer_ident)
        except Filer.DoesNotExist:
            self.stderr.write(f"Filer not found: {filer_ident}")
            return

        base_qs = Contribution.objects.filter(
            filer_id=filer_ident,
            contribution_amount__isnull=False,
        )

        incoming_qs_all = base_qs.filter(record_type="RCPT")
        incoming_monetary_qs = incoming_qs_all.filter(sched_form_type_cd="A1")
        incoming_non_monetary_qs = incoming_qs_all.filter(sched_form_type_cd="A2")

        incoming_monetary_count = int(incoming_monetary_qs.count())
        incoming_non_monetary_count = int(incoming_non_monetary_qs.count())

        # DB table/column names (respect db_column)
        table_name = Contribution._meta.db_table
        filer_col = model_col(Contribution, "filer")          # likely "filerIdent"
        amount_col = model_col(Contribution, "contribution_amount")  # likely "contributionAmount"
        record_col = model_col(Contribution, "record_type")          # likely "recordType"

        qt = qn(table_name)
        qf = qn(filer_col)
        qa = qn(amount_col)
        qr = qn(record_col)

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
                  AND {qr} = %s
                """,
                [filer_ident, "RCPT"],
            )
            row = cursor.fetchone()

        total_count = int(row[0] or 0)
        total_amount = row[1] if row[1] is not None else Decimal("0")
        avg_amount = row[2] if row[2] is not None else Decimal("0")
        median_amount = row[3] if row[3] is not None else Decimal("0")

        # Contributions BY the PAC are recorded as RCPT entries where contributor_id is one of this filer's linked contributors.
        linked_ids = []
        if hasattr(filer, "linked_contributors"):
            linked_ids = list(filer.linked_contributors.values_list("id", flat=True))
        elif hasattr(filer, "as_contributor"):
            try:
                linked_ids = [filer.as_contributor.pk]
            except Exception:
                linked_ids = []

        outgoing_qs_all = (
            Contribution.objects.filter(
                contributor_id__in=linked_ids,
                contribution_amount__isnull=False,
                record_type="RCPT",
            )
            .exclude(filer_id=filer_ident)
            .select_related("filer")
        ) if linked_ids else Contribution.objects.none()

        outgoing_monetary_qs = outgoing_qs_all.filter(sched_form_type_cd="A1")
        outgoing_non_monetary_qs = outgoing_qs_all.filter(sched_form_type_cd="A2")

        outgoing_monetary_count = int(outgoing_monetary_qs.count())
        outgoing_non_monetary_count = int(outgoing_non_monetary_qs.count())

        outgoing_count = outgoing_qs_all.count()

        if incoming_monetary_count <= 0 and incoming_non_monetary_count <= 0 and outgoing_monetary_count <= 0 and outgoing_non_monetary_count <= 0:
            self.stdout.write(f"No contributions for filer {filer_ident}")
            return

        avg_amount = Decimal(avg_amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        median_amount = Decimal(median_amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

        with connection.cursor() as cursor:
            set_local_if_exists(cursor, "max_parallel_workers_per_gather", "0")
            set_local_if_exists(cursor, "enable_parallel_append", "off")
            set_local_if_exists(cursor, "enable_parallel_hash", "off")

        entity_name = strip_parentheticals(filer.filer_name)
        entity_ident = filer.filer_ident

        entity_type = "Donor" if donor_mode else "PAC"
        by_word = "by" if donor_mode else "BY"
        entity_phrase = f"the {entity_type}"

        def row_highlight_for(other_filer):
            if not other_filer:
                return None
            if not isinstance(other_filer, Filer):
                try:
                    other_filer = Filer.objects.get(pk=str(other_filer))
                except Exception:
                    return None
            is_republican = bool(getattr(other_filer, "republican", False))
            is_democrat = bool(getattr(other_filer, "democrat", False))
            is_billionaire = bool(getattr(other_filer, "billionaire", False))



            # billionaire supersedes party highlighting
            if is_billionaire:
                return "billionaire"

            if is_democrat:
                return "democrat"
            if is_republican:
                return "republican"
            return None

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
            spaceBefore=8,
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

        # Standard 3-column money/name/date table widths
        amount_col_width = 1.15 * inch
        date_col_width = 1.5 * inch
        middle_col_width = max(doc.width - (amount_col_width + date_col_width), 3.0 * inch)


        elements = []

        elements.append(Paragraph(f"{entity_type} Summary Report", title_style))
        elements.append(Spacer(1, 14))

        info_lines = [
            f"<b>Entity:</b> {entity_name}",
        ]
        if not donor_mode:
            info_lines.append(f"<b>Filer ID:</b> {entity_ident}")
        info_lines.extend(
            [
                "<b>Prepared By:</b> David V Bryan",
                f"<b>Date Generated:</b> {today}",
            ]
        )
        info_text = "<br/>".join(info_lines)
        elements.append(Paragraph(info_text, normal))
        elements.append(Spacer(1, 12))

        elements.append(Paragraph(divider, normal))
        elements.append(Spacer(1, 10))
        # Overview
        if donor_mode:
            to_total = Decimal("0")
            to_non_monetary_count = 0
        else:
            to_total = incoming_monetary_qs.aggregate(s=Sum("contribution_amount"))["s"] or Decimal("0")
            to_non_monetary_count = incoming_non_monetary_count

        by_total = outgoing_monetary_qs.aggregate(s=Sum("contribution_amount"))["s"] or Decimal("0")
        by_non_monetary_count = outgoing_non_monetary_count

        cand_count_monetary = outgoing_monetary_qs.exclude(filer_id__isnull=True).values("filer_id").distinct().count()
        cand_count_non_monetary = outgoing_non_monetary_qs.exclude(filer_id__isnull=True).values("filer_id").distinct().count()
        avg_by = outgoing_monetary_qs.aggregate(a=Avg("contribution_amount"))["a"] or Decimal("0")

        def _money_int(d: Decimal) -> int:
            d = d or Decimal("0")
            return int(Decimal(d).quantize(Decimal("1"), rounding=ROUND_DOWN))
        overview_rows = []
        if not donor_mode:
            overview_rows.extend(
                [
                    [
                        Paragraph(f"<b>Total Monetary Contributions TO {entity_phrase}</b>", table_cell),
                        Paragraph(f"<b>${_money_int(to_total):,}</b>", table_cell),
                    ],
                    [
                        Paragraph(f"<b>Non-Monetary Contributions TO {entity_phrase} (count)</b>", table_cell),
                        Paragraph(f"<b>{to_non_monetary_count:,}</b>", table_cell),
                    ],
                ]
            )

        overview_rows.extend(
            [
                [
                    Paragraph(f"<b>Total Monetary Contributions {by_word} {entity_phrase}</b>", table_cell),
                    Paragraph(f"<b>${_money_int(by_total):,}</b>", table_cell),
                ],
                [
                    Paragraph(f"<b>Non-Monetary Contributions {by_word} {entity_phrase} (count)</b>", table_cell),
                    Paragraph(f"<b>{by_non_monetary_count:,}</b>", table_cell),
                ],
                [
                    Paragraph("<b>Number of Candidates Funded (monetary)</b>", table_cell),
                    Paragraph(f"<b>{cand_count_monetary}</b>", table_cell),
                ],
                [
                    Paragraph("<b>Number of Candidates Funded (non-monetary)</b>", table_cell),
                    Paragraph(f"<b>{cand_count_non_monetary}</b>", table_cell),
                ],
                [
                    Paragraph(f"<b>Average Monetary Contribution {by_word} {entity_phrase}</b>", table_cell),
                    Paragraph(f"<b>${_money_int(avg_by):,}</b>", table_cell),
                ],
            ]
        )


        elements.append(Paragraph("Overview", section_header))
        elements.append(Spacer(1, 6))
        t_over = Table(overview_rows, colWidths=[doc.width * 0.62, doc.width * 0.38])
        t_over.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("BOX", (0, 0), (-1, -1), 0.25, colors.grey),
                ]
            )
        )
        elements.append(t_over)
        elements.append(Spacer(1, 10))

        if not donor_mode:
            elements.append(Paragraph(f"Top Monetary Funders of {entity_name}", section_header))
            elements.append(Spacer(1, 6))


            incoming_qs = incoming_monetary_qs

            qs_in = incoming_qs.select_related("contributor")
            if hasattr(Contributor, "linked_filer"):
                qs_in = qs_in.select_related("contributor__linked_filer")



            # Dedupe contributors by other_names connected components:
            # collapse all contributors in the same other_names component to one grouping key (representative id)
            donor_ids = list(
                incoming_qs_all.exclude(contributor_id__isnull=True)
                .values_list("contributor_id", flat=True)
                .distinct()
            )

            rep_map = {}
            rep_meta = {}

            if donor_ids:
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

                # Expand closure so chains via intermediates dedupe too
                visited = set(donor_ids)
                frontier = set(donor_ids)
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
                    filer_obj = getattr(primary_obj, "linked_filer", None) if primary_obj is not None else None
                    if filer_obj is None:
                        for cid in comp:
                            o = id_to_obj.get(cid)
                            if o is None:
                                continue
                            lf = getattr(o, "linked_filer", None)
                            if lf is not None:
                                filer_obj = lf
                                break
                    if not name:
                        o = id_to_obj.get(rep)
                        name = o.canonical_name if o else "Unknown"
                    rep_meta[rep] = {
                        "name": name or "Unknown",
                        "filer": filer_obj
                    }
                    for cid in comp:
                        rep_map[cid] = rep
            groups = {}
            for c in qs_in:
                if c.contributor_id is None:
                    key = ("UNKNOWN",)
                else:
                    key = rep_map.get(c.contributor_id, c.contributor_id)
                g = groups.get(key)
                if g is None:
                    if isinstance(key, tuple):
                        contrib_name = "Unknown"
                        contrib_filer = None
                    else:
                        meta = rep_meta.get(key) or {}
                        contrib_name = meta.get("name") or "Unknown"
                        contrib_filer = meta.get("filer")
                    g = {
                        "name": contrib_name,
                        "filer": contrib_filer,
                        "total": Decimal("0"),
                        "count": 0,
                        "dt": c.contribution_dt
                    }
                    groups[key] = g
                amt = c.contribution_amount or Decimal("0")
                g["total"] += amt
                g["count"] += 1

            rows = list(groups.values())
            rows.sort(key=lambda r: (r["total"] or Decimal("0"), r["count"]), reverse=True)
            rows = rows[:top_n]

            table_data = [
                [
                    Paragraph("Amount", table_hdr),
                    Paragraph("Contributor", table_hdr),
                    Paragraph("Contribution Date", table_hdr),
                ]
            ]

            badguy_rows = []
            billionaire_rows = []
            democrat_rows = []
            republican_rows = []

            for r in rows:
                amt_int = int((r["total"] or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_DOWN))
                dt = ""
                if r["count"] == 1:
                    dt = r["dt"].strftime("%Y-%m-%d") if r["dt"] else ""
                else:
                    dt = f'{r["count"]} donations'

                row_idx = len(table_data)
                hl = row_highlight_for(r["filer"])
                if not hl and r.get("contributor_badguy"):
                    hl = "False"
                if hl == "billionaire":
                    billionaire_rows.append(row_idx)
                elif hl == "democrat":
                    democrat_rows.append(row_idx)
                elif hl == "republican":
                    republican_rows.append(row_idx)
                elif hl == "False":
                    badguy_rows.append(row_idx)

                table_data.append(
                    [
                        Paragraph(f"${amt_int:,}", table_cell),
                        Paragraph(r["name"], table_cell),
                        Paragraph(dt, table_cell),
                    ]
                )
            amount_col_width = 1.15 * inch
            date_col_width = 1.5 * inch
            middle_col_width = max(doc.width - (amount_col_width + date_col_width), 3.0 * inch)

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
            for r in billionaire_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), BILLIONAIRE_BG),
                        ("TEXTCOLOR", (1, r), (1, r), BILLIONAIRE_FG),
                    ]
                )
            for r in democrat_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), DEMOCRAT_BG),
                        ("TEXTCOLOR", (1, r), (1, r), DEMOCRAT_FG),
                    ]
                )
            for r in republican_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), REPUBLICAN_BG),
                        ("TEXTCOLOR", (1, r), (1, r), REPUBLICAN_FG),
                    ]
                )
            for r in badguy_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), BAD_GUY_BG),
                        ("TEXTCOLOR", (1, r), (1, r), BAD_GUY_FG),
                    ]
                )
            t.setStyle(TableStyle(table_styles))
            elements.append(t)

            if incoming_non_monetary_count > 0:
                elements.append(PageBreak())
                elements.append(Paragraph(f"Top Non-Monetary Funders of {entity_name}", section_header))
                elements.append(Spacer(1, 6))

                incoming_qs_nm = incoming_non_monetary_qs
                qs_in_nm = incoming_qs_nm.select_related("contributor")
                if hasattr(Contributor, "linked_filer"):
                    qs_in_nm = qs_in_nm.select_related("contributor__linked_filer")

                groups_nm = {}
                for c in qs_in_nm:
                    if c.contributor_id is None:
                        key = ("UNKNOWN",)
                    else:
                        key = rep_map.get(c.contributor_id, c.contributor_id)
                    g = groups_nm.get(key)
                    if g is None:
                        if isinstance(key, tuple):
                            contrib_name = "Unknown"
                            contrib_filer = None
                        else:
                            meta = rep_meta.get(key) or {}
                            contrib_name = meta.get("name") or "Unknown"
                            contrib_filer = meta.get("filer")
                        g = {
                            "name": contrib_name,
                            "filer": contrib_filer,
                            "total": Decimal("0"),
                            "count": 0,
                            "dt": c.contribution_dt,
                        }
                        groups_nm[key] = g
                    amt = c.contribution_amount or Decimal("0")
                    g["total"] += amt
                    g["count"] += 1

                rows_nm = list(groups_nm.values())
                rows_nm.sort(key=lambda r: (r["total"] or Decimal("0"), r["count"]), reverse=True)
                rows_nm = rows_nm[:top_n]

                table_data_nm = [
                    [
                        Paragraph("Amount", table_hdr),
                        Paragraph("Contributor", table_hdr),
                        Paragraph("Contribution Date", table_hdr),
                    ]
                ]

                badguy_rows_nm = []
                billionaire_rows_nm = []
                democrat_rows_nm = []
                republican_rows_nm = []

                for r in rows_nm:
                    amt_int = int((r["total"] or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_DOWN))
                    dt = ""
                    if r["count"] == 1:
                        dt = r["dt"].strftime("%Y-%m-%d") if r["dt"] else ""
                    else:
                        dt = f"{r['count']} donations"

                    row_idx = len(table_data_nm)
                    hl = row_highlight_for(r["filer"])
                    if not hl and r.get("contributor_badguy"):
                        hl = "False"
                    if hl == "billionaire":
                        billionaire_rows_nm.append(row_idx)
                    elif hl == "democrat":
                        democrat_rows_nm.append(row_idx)
                    elif hl == "republican":
                        republican_rows_nm.append(row_idx)
                    elif hl == "False":
                        badguy_rows_nm.append(row_idx)

                    table_data_nm.append(
                        [
                            Paragraph(f"${amt_int:,}", table_cell),
                            Paragraph(r["name"], table_cell),
                            Paragraph(dt, table_cell),
                        ]
                    )

                t_nm = Table(
                    table_data_nm,
                    colWidths=[amount_col_width, middle_col_width, date_col_width],
                    repeatRows=1,
                )
                table_styles_nm = [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("ALIGN", (0, 0), (0, -1), "RIGHT"),
                    ("ALIGN", (2, 1), (2, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("BOX", (0, 0), (-1, -1), 0.25, colors.grey),
                ]
                for rr in billionaire_rows_nm:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), BILLIONAIRE_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), BILLIONAIRE_FG),
                        ]
                    )
                for rr in democrat_rows_nm:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), DEMOCRAT_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), DEMOCRAT_FG),
                        ]
                    )
                for rr in republican_rows_nm:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), REPUBLICAN_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), REPUBLICAN_FG),
                        ]
                    )
                for rr in badguy_rows_nm:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), BAD_GUY_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), BAD_GUY_FG),
                        ]
                    )
                t_nm.setStyle(TableStyle(table_styles_nm))
                elements.append(t_nm)

        elements.append(Paragraph(divider, normal))
        elements.append(Spacer(1, 10))

        elements.append(Paragraph(f"Contributions {by_word} {entity_name} over ${threshold:,}", section_header))
        elements.append(Spacer(1, 6))

        linked_qs = None
        if hasattr(filer, "linked_contributors"):
            linked_qs = filer.linked_contributors.all()
        elif hasattr(filer, "as_contributor"):
            # legacy reverse one-to-one
            try:
                linked_qs = Contributor.objects.filter(pk=filer.as_contributor.pk)
            except Exception:
                linked_qs = Contributor.objects.none()
        else:
            linked_qs = Contributor.objects.none()

        linked_ids = list(linked_qs.values_list("id", flat=True))

        by_table_data = [
            [
                Paragraph("Amount", table_hdr),
                Paragraph("Candidate", table_hdr),
                Paragraph("Contribution Date", table_hdr),
            ]
        ]

        by_badguy_rows = []
        by_billionaire_rows = []
        by_democrat_rows = []
        by_republican_rows = []

        groups_by = {}
        for c in outgoing_monetary_qs:
            cand_id = c.filer_id if c.filer_id is not None else ("UNKNOWN",)
            g = groups_by.get(cand_id)
            if g is None:
                cand_raw = ""
                cand_filer = getattr(c, "filer", None)
                if cand_filer:
                    cand_raw = (getattr(cand_filer, "filer_name", "") or getattr(cand_filer, "filer_name_short", "") or "")
                cand_name = strip_parentheticals(cand_raw) or "Unknown"
                g = {
                    "name": cand_name,
                    "filer": cand_filer,
                    "total": Decimal("0"),
                    "count": 0,
                    "dt": c.contribution_dt
                }
                groups_by[cand_id] = g
            amt = c.contribution_amount or Decimal("0")
            g["total"] += amt
            g["count"] += 1

        rows_by = list(groups_by.values())
        rows_by = [r for r in rows_by if (r["total"] or Decimal("0")) >= Decimal(str(threshold))]
        rows_by.sort(key=lambda r: (r["total"] or Decimal("0"), r["count"]), reverse=True)

        for r in rows_by:
            amt_int = int((r["total"] or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_DOWN))
            dt = ""
            if r["count"] == 1:
                dt = r["dt"].strftime("%Y-%m-%d") if r["dt"] else ""
            else:
                dt = f'{r["count"]} donations'

            row_idx = len(by_table_data)
            hl = row_highlight_for(r["filer"])
            if hl == "billionaire":
                by_billionaire_rows.append(row_idx)
            elif hl == "democrat":
                by_democrat_rows.append(row_idx)
            elif hl == "republican":
                by_republican_rows.append(row_idx)
            elif hl == "False":
                by_badguy_rows.append(row_idx)

            by_table_data.append(
                [
                    Paragraph(f"${amt_int:,}", table_cell),
                    Paragraph(r["name"], table_cell),
                    Paragraph(dt, table_cell),
                ]
            )

        if len(by_table_data) == 1:
            elements.append(Paragraph("No matching contributions found.", normal))
            elements.append(Spacer(1, 6))
        else:
            t_by = Table(
                by_table_data,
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
            for r in by_billionaire_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), BILLIONAIRE_BG),
                        ("TEXTCOLOR", (1, r), (1, r), BILLIONAIRE_FG),
                    ]
                )
            for r in by_democrat_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), DEMOCRAT_BG),
                        ("TEXTCOLOR", (1, r), (1, r), DEMOCRAT_FG),
                    ]
                )
            for r in by_republican_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), REPUBLICAN_BG),
                        ("TEXTCOLOR", (1, r), (1, r), REPUBLICAN_FG),
                    ]
                )
            for r in by_badguy_rows:
                table_styles.extend(
                    [
                        ("BACKGROUND", (0, r), (-1, r), BAD_GUY_BG),
                        ("TEXTCOLOR", (1, r), (1, r), BAD_GUY_FG),
                    ]
                )
            t_by.setStyle(TableStyle(table_styles))
            elements.append(t_by)
            elements.append(Spacer(1, 6))

        if outgoing_non_monetary_count > 0:
            elements.append(PageBreak())
            elements.append(Paragraph(f"Top Non-Monetary Contributions {by_word} {entity_name}", section_header))
            elements.append(Spacer(1, 6))

            by_nm_table_data = [
                [
                    Paragraph("Amount", table_hdr),
                    Paragraph("Candidate", table_hdr),
                    Paragraph("Contribution Date", table_hdr),
                ]
            ]

            by_nm_badguy_rows = []
            by_nm_billionaire_rows = []
            by_nm_democrat_rows = []
            by_nm_republican_rows = []

            groups_by_nm = {}
            for c in outgoing_non_monetary_qs:
                cand_id = c.filer_id if c.filer_id is not None else ("UNKNOWN",)
                g = groups_by_nm.get(cand_id)
                if g is None:
                    cand_raw = ""
                    cand_filer = getattr(c, "filer", None)
                    if cand_filer:
                        cand_raw = (
                            getattr(cand_filer, "filer_name", "")
                            or getattr(cand_filer, "filer_name_short", "")
                            or ""
                        )
                    cand_name = strip_parentheticals(cand_raw) or "Unknown"
                    g = {
                        "name": cand_name,
                        "filer": cand_filer,
                        "total": Decimal("0"),
                        "count": 0,
                        "dt": c.contribution_dt,
                    }
                    groups_by_nm[cand_id] = g
                amt = c.contribution_amount or Decimal("0")
                g["total"] += amt
                g["count"] += 1

            rows_by_nm = list(groups_by_nm.values())
            rows_by_nm.sort(key=lambda r: (r["total"] or Decimal("0"), r["count"]), reverse=True)
            rows_by_nm = rows_by_nm[:top_n]

            for r in rows_by_nm:
                amt_int = int((r["total"] or Decimal("0")).quantize(Decimal("1"), rounding=ROUND_DOWN))
                if r["count"] == 1:
                    dt = r["dt"].strftime("%Y-%m-%d") if r["dt"] else ""
                else:
                    dt = f"{r['count']} donations"

                row_idx = len(by_nm_table_data)
                hl = row_highlight_for(r["filer"])
                if hl == "billionaire":
                    by_nm_billionaire_rows.append(row_idx)
                elif hl == "democrat":
                    by_nm_democrat_rows.append(row_idx)
                elif hl == "republican":
                    by_nm_republican_rows.append(row_idx)
                elif hl == "False":
                    by_nm_badguy_rows.append(row_idx)

                by_nm_table_data.append(
                    [
                        Paragraph(f"${amt_int:,}", table_cell),
                        Paragraph(r["name"], table_cell),
                        Paragraph(dt, table_cell),
                    ]
                )

            if len(by_nm_table_data) == 1:
                elements.append(Paragraph("No matching contributions found.", normal))
                elements.append(Spacer(1, 6))
            else:
                t_by_nm = Table(
                    by_nm_table_data,
                    colWidths=[amount_col_width, middle_col_width, date_col_width],
                    repeatRows=1,
                )
                table_styles_nm = [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("ALIGN", (0, 0), (0, -1), "RIGHT"),
                    ("ALIGN", (2, 1), (2, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("BOX", (0, 0), (-1, -1), 0.25, colors.grey),
                ]
                for rr in by_nm_billionaire_rows:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), BILLIONAIRE_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), BILLIONAIRE_FG),
                        ]
                    )
                for rr in by_nm_democrat_rows:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), DEMOCRAT_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), DEMOCRAT_FG),
                        ]
                    )
                for rr in by_nm_republican_rows:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), REPUBLICAN_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), REPUBLICAN_FG),
                        ]
                    )
                for rr in by_nm_badguy_rows:
                    table_styles_nm.extend(
                        [
                            ("BACKGROUND", (0, rr), (-1, rr), BAD_GUY_BG),
                            ("TEXTCOLOR", (1, rr), (1, rr), BAD_GUY_FG),
                        ]
                    )
                t_by_nm.setStyle(TableStyle(table_styles_nm))
                elements.append(t_by_nm)
                elements.append(Spacer(1, 6))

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
        source_text = "<b>Sources:</b><br/><br/>" + "<br/>".join(source_lines)
        elements.append(Paragraph(source_text, normal))

        elements.append(Spacer(1, 10))
        elements.append(Paragraph("If you find this information helpful, please consider a small donation to Bexar County Young Democrats.", donation_style))

        flags_text = (
            f"FLAGS filer_ident={filer_ident}; "
            f"top={top_n}; "
            f"notes={','.join(notes_list) if notes_list else 'NONE'}; "
            f"sources={','.join(['TEC'] + sources_list) if sources_list else 'TEC'}"
        )
        elements.append(Spacer(1, 2))
        elements.append(Paragraph(flags_text, invisible_style))

        doc.build(elements)

        self.stdout.write(f"Saved report to {out_path}")
