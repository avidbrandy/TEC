# TEC/management/commands/list_duplicate_contributions.py

import csv
import time

from django.core.management.base import BaseCommand
from django.db.models import Count

from TEC.models import Contribution


LOG_INTERVAL = 15.0  # seconds between status logs


class Command(BaseCommand):
    help = (
        "Find duplicate contribution transactions across all formTypeCd values. "
        "Duplicates are defined as rows sharing the same filer_id, contributor_id, "
        "contribution_amount, and contribution_dt. All related rows are written to a CSV."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--out",
            type=str,
            default="duplicate_contributions.csv",
            help="Output CSV path (default: duplicate_contributions.csv)",
        )
        parser.add_argument(
            "--filer-id",
            type=str,
            default=None,
            help="Limit to a single filer_id (optional)",
        )

    def handle(self, *args, **options):
        out_path = options["out"]
        filer_id_filter = options.get("filer_id")

        base_qs = Contribution.objects.all()

        if filer_id_filter:
            base_qs = base_qs.filter(filer_id=filer_id_filter)
            self.stdout.write(f"Limiting scan to filer_id={filer_id_filter}")
        else:
            self.stdout.write("Scanning all contributions for duplicate transactions...")

        # group by duplicate key
        dup_groups = (
            base_qs.values(
                "filer_id",
                "contributor_id",
                "contribution_amount",
                "contribution_dt",
            )
            .annotate(cnt=Count("id"))
            .filter(cnt__gt=1)
        )

        total_groups = dup_groups.count()
        self.stdout.write(f"Found {total_groups} duplicate key groups.")

        processed_groups = 0
        total_rows_written = 0
        last_log = time.time()

        with open(out_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "group_index",
                    "filer_id",
                    "filer_name",
                    "contributor_id",
                    "contributor_canonical_name",
                    "contribution_id",
                    "contribution_info_id",
                    "form_type_cd",
                    "record_type",
                    "sched_form_type_cd",
                    "report_info_ident",
                    "received_dt",
                    "contribution_dt",
                    "contribution_amount",
                    "info_only_flag",
                    "itemize_flag",
                    "travel_flag",
                    "contribution_descr",
                ]
            )

            for idx, g in enumerate(dup_groups.iterator(chunk_size=1000), start=1):
                processed_groups += 1

                filer_id = g["filer_id"]
                contributor_id = g["contributor_id"]
                amount = g["contribution_amount"]
                contrib_dt = g["contribution_dt"]

                group_qs = (
                    Contribution.objects.select_related("filer", "contributor")
                    .filter(
                        filer_id=filer_id,
                        contributor_id=contributor_id,
                        contribution_amount=amount,
                        contribution_dt=contrib_dt,
                    )
                    .order_by("id")
                )

                self.stdout.write(
                    f"\nGroup {idx}/{total_groups}: "
                    f"filer_id={filer_id}, contributor_id={contributor_id}, "
                    f"amount={amount}, contribution_dt={contrib_dt}"
                )

                for c in group_qs:
                    filer_name = getattr(c.filer, "filer_name", "") if c.filer_id else ""
                    contrib_name = (
                        getattr(c.contributor, "canonical_name", "")
                        if c.contributor_id
                        else ""
                    )

                    self.stdout.write(
                        f"  Contribution id={c.id}, contributionInfoId={c.contribution_info_id}, "
                        f"formTypeCd={c.form_type_cd}, filer={filer_name}, contributor={contrib_name}"
                    )

                    writer.writerow(
                        [
                            idx,
                            c.filer_id,
                            filer_name,
                            c.contributor_id,
                            contrib_name,
                            c.id,
                            c.contribution_info_id,
                            c.form_type_cd,
                            c.record_type,
                            c.sched_form_type_cd,
                            c.report_info_ident,
                            c.received_dt.isoformat() if c.received_dt else "",
                            c.contribution_dt.isoformat() if c.contribution_dt else "",
                            f"{c.contribution_amount:.2f}"
                            if c.contribution_amount is not None
                            else "",
                            c.info_only_flag,
                            c.itemize_flag,
                            c.travel_flag,
                            (c.contribution_descr or "").replace("\n", " ").strip(),
                        ]
                    )
                    total_rows_written += 1

                last_log = self._maybe_log(
                    processed_groups,
                    total_groups,
                    total_rows_written,
                    last_log,
                )

        self.stdout.write(
            f"\nDone. groups_processed={processed_groups}/{total_groups}, "
            f"rows_written={total_rows_written}, "
            f"report={out_path}"
        )

    def _maybe_log(
        self,
        processed_groups,
        total_groups,
        total_rows_written,
        last_log,
    ):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                f"[STATUS] groups_processed={processed_groups}/{total_groups}, "
                f"rows_written={total_rows_written}"
            )
            return now
        return last_log
