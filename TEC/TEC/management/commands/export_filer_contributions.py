# TEC/management/commands/list_all_contributions.py

import csv
import os
import re

from django.core.management.base import BaseCommand
from django.db.models import Q

from TEC.models import Filer, Contributor, Contribution


def _as_str(v):
    if v is None:
        return ""
    return str(v)


def _safe_filename(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"[^A-Za-z0-9]+", "_", s)
    s = s.strip("_")
    return s or "filer"


class Command(BaseCommand):
    help = (
        "Export to CSV Contribution rows that are either:\n"
        "  (1) Made by contributors linked to the given filer (Contributor.linked_filer_id = --filer-id), or\n"
        "  (2) Made to the filer itself (Contribution.filer_id = --filer-id).\n"
        "Input: --filer-id (Filer PK; maps to Filer.filer_ident / db column filerIdent).\n"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--filer-id",
            type=str,
            required=True,
            help="Filer PK (filerIdent).",
        )
        parser.add_argument(
            "--out",
            type=str,
            default=None,
            help="Output CSV path or directory (default: reports/temp/<filer_name>_<filer_id>_contributions.csv).",
        )

    def handle(self, *args, **options):
        filer_id = (options.get("filer_id") or "").strip()
        out_path = options.get("out")

        if not filer_id:
            self.stderr.write("Missing --filer-id")
            return

        try:
            filer = Filer.objects.only("filer_ident", "filer_name", "filer_name_short").get(pk=filer_id)
        except Filer.DoesNotExist:
            self.stderr.write(f"Filer not found: {filer_id}")
            return

        filer_display_name = filer.filer_name or filer.filer_name_short or "filer"
        default_filename = f"{_safe_filename(filer_display_name)}_{filer_id}_contributions.csv"

        if not out_path:
            out_dir = os.path.join("reports", "temp")
            os.makedirs(out_dir, exist_ok=True)
            out_path = os.path.join(out_dir, default_filename)
        else:
            out_path = os.path.expanduser(out_path)
            if out_path.endswith(os.sep) or out_path.endswith("/") or os.path.isdir(out_path):
                out_dir = out_path.rstrip("/\\")
                os.makedirs(out_dir, exist_ok=True)
                out_path = os.path.join(out_dir, default_filename)
            else:
                out_dir = os.path.dirname(out_path)
                if out_dir:
                    os.makedirs(out_dir, exist_ok=True)

        linked_contrib_ids = list(
            Contributor.objects.filter(linked_filer_id=filer_id).values_list("id", flat=True)
        )

        contrib_fields = [f.attname for f in Contribution._meta.fields]

        extra_fields = [
            "filer_name",
            "contributor_canonical_name",
            "contributor_linked_filer_id",
        ]
        header = contrib_fields + extra_fields

        out_fh = None
        try:
            out_fh = open(out_path, "w", newline="", encoding="utf-8")
            writer_fh = out_fh

            w = csv.writer(writer_fh)
            w.writerow(header)

            filters = Q(filer_id=filer_id)
            if linked_contrib_ids:
                filters |= Q(contributor_id__in=linked_contrib_ids)

            qs = (
                Contribution.objects.filter(filters)
                .select_related("filer", "contributor")
                .order_by("contribution_dt", "contribution_info_id")
            )

            for c in qs.iterator(chunk_size=5000):
                row = [_as_str(getattr(c, fn, "")) for fn in contrib_fields]

                filer_name = ""
                if getattr(c, "filer", None):
                    filer_name = c.filer.filer_name or c.filer.filer_name_short or ""

                contributor_name = ""
                contributor_linked_filer_id = ""
                if getattr(c, "contributor", None):
                    contributor_name = c.contributor.canonical_name or ""
                    contributor_linked_filer_id = _as_str(getattr(c.contributor, "linked_filer_id", ""))

                row.extend(
                    [
                        filer_name,
                        contributor_name,
                        contributor_linked_filer_id,
                    ]
                )
                w.writerow(row)
        finally:
            if out_fh:
                out_fh.close()