# TEC/management/commands/find_contribution.py

import os
import csv
import time

from django.core.management.base import BaseCommand


LOG_INTERVAL = 15.0  # seconds between progress logs


class Command(BaseCommand):
    help = (
        "Scan all CSV files in a folder and report which files contain "
        "contributions from a given Filer or Contributor (by canonical name, "
        "case-insensitive)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "folder",
            type=str,
            help="Folder containing CSV files",
        )
        parser.add_argument(
            "--filer-ident",
            type=str,
            default=None,
            help="Match filerIdent == this value",
        )
        parser.add_argument(
            "--contributor-name",
            type=str,
            default=None,
            help="Match contributor canonical name (case-insensitive)",
        )

    def handle(self, *args, **options):
        folder = options["folder"]
        filer_ident = (options["filer_ident"] or "").strip()
        contributor_name = (options["contributor_name"] or "").strip()

        if not filer_ident and not contributor_name:
            self.stderr.write("You must provide at least --filer-ident or --contributor-name.")
            return

        if not os.path.isdir(folder):
            self.stderr.write(f"Folder not found: {folder}")
            return

        target_contrib_canonical = None
        if contributor_name:
            target_contrib_canonical = contributor_name.strip().casefold()

        csv_files = [
            os.path.join(folder, fn)
            for fn in os.listdir(folder)
            if fn.lower().endswith(".csv")
        ]

        total_files = len(csv_files)
        self.stdout.write(f"Scanning {total_files} CSV files in {folder}...")

        files_with_matches = []
        processed_files = 0
        checked_rows = 0
        last_log = time.time()

        for path in csv_files:
            processed_files += 1
            file_has_match = False

            try:
                with open(path, newline="", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        checked_rows += 1

                        # filer match
                        filer_match = False
                        if filer_ident:
                            row_filer = (row.get("filerIdent") or "").strip()
                            if row_filer == filer_ident:
                                filer_match = True

                        # contributor match
                        contrib_match = False
                        if target_contrib_canonical is not None:
                            canonical = self._canonical_contributor_name(row)
                            if canonical.casefold() == target_contrib_canonical:
                                contrib_match = True

                        if filer_match or contrib_match:
                            file_has_match = True
                            break

                        last_log = self._maybe_log_status(
                            processed_files,
                            total_files,
                            checked_rows,
                            last_log,
                        )
            except Exception as e:
                self.stderr.write(f"Error reading {path}: {e}")
                continue

            if file_has_match:
                files_with_matches.append(path)
                self.stdout.write(f"[MATCH] {path}")

        self.stdout.write(
            f"\nDone. files_scanned={processed_files}, rows_checked={checked_rows}, "
            f"files_with_matches={len(files_with_matches)}"
        )
        if files_with_matches:
            self.stdout.write("Files containing matching contributions:")
            for fn in files_with_matches:
                self.stdout.write(f"  {fn}")

    def _canonical_contributor_name(self, row):
        org = (row.get("contributorNameOrganization") or row.get("pledgerNameOrganization") or "").strip()
        last = (row.get("contributorNameLast") or row.get("pledgerNameLast") or "").strip()
        first = (row.get("contributorNameFirst") or row.get("pledgerNameFirst") or "").strip()
        suffix = (row.get("contributorNameSuffixCd") or row.get("pledgerNameSuffixCd") or "").strip()
        prefix = (row.get("contributorNamePrefixCd") or row.get("pledgerNamePrefixCd") or "").strip()
        short = (row.get("contributorNameShort") or row.get("pledgerNameShort") or "").strip()

        if org:
            return org

        parts = []
        if prefix:
            parts.append(prefix)
        if first:
            parts.append(first)
        if last:
            parts.append(last)
        if suffix:
            parts.append(suffix)

        name = " ".join(parts).strip()
        if name:
            return name
        if short:
            return short
        return "UNKNOWN"

    def _maybe_log_status(
        self,
        processed_files,
        total_files,
        checked_rows,
        last_log,
    ):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                f"[STATUS] files_processed={processed_files}/{total_files}, "
                f"rows_checked={checked_rows}"
            )
            return now
        return last_log
