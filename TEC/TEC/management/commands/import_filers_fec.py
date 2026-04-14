# import_fec_filers.py
# Place at: <your_app>/management/commands/import_fec_filers.py

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Tuple

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ...models import Filer


_RE_PARENS = re.compile(r"\s*\([^)]*\)")


def _clean(s: str) -> str:
    return (s or "").strip()


def _strip_parens(s: str) -> str:
    return _RE_PARENS.sub("", s).strip()


def parse_fec_name(cand_name: str) -> Tuple[str, str, str]:
    raw = _clean(cand_name)
    primary = raw.split(" / ", 1)[0]
    primary = _strip_parens(primary)
    primary = primary.replace('\\"', '"').replace("  ", " ").strip()

    if "," not in primary:
        parts = primary.split()
        if not parts:
            return ("", "", "")
        return (parts[-1], " ".join(parts[:-1]), "")

    last, rest = [p.strip() for p in primary.split(",", 1)]
    rest_parts = rest.split()
    if not rest_parts:
        return (last, "", "")

    suffixes = {"JR", "SR", "II", "III", "IV", "V", "VI", "VII", "VIII"}
    suffix = ""
    if rest_parts[-1].upper().strip(".") in suffixes:
        suffix = rest_parts[-1].upper().strip(".")
        rest_parts = rest_parts[:-1]

    first = " ".join(rest_parts).strip()
    return (last, first, suffix)


def fec_filer_ident(cand_id: str) -> str:
    return f"FEC_{_clean(cand_id)}"


class Command(BaseCommand):
    help = "Import FEC candidates (candidate master cn.txt exported as filers.csv) into Filer."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--limit", type=int, default=0)

    @transaction.atomic
    def handle(self, *args, **opts):
        csv_path = Path(opts["csv_path"])
        if not csv_path.exists():
            raise CommandError(f"CSV not found: {csv_path}")

        dry_run = bool(opts["dry_run"])
        limit = int(opts["limit"] or 0)

        created = 0
        updated = 0
        processed = 0

        with csv_path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            required = {
                "CAND_ID",
                "CAND_NAME",
                "CAND_PTY_AFFILIATION",
                "CAND_OFFICE_ST",
                "CAND_OFFICE",
                "CAND_OFFICE_DISTRICT",
                "CAND_ICI",
                "CAND_STATUS",
                "CAND_PCC",
                "CAND_ST1",
                "CAND_ST2",
                "CAND_CITY",
                "CAND_ST",
                "CAND_ZIP",
            }
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise CommandError(f"CSV missing required columns: {sorted(missing)}")

            for row in reader:
                processed += 1
                if limit and processed > limit:
                    break

                cand_id = _clean(row.get("CAND_ID", ""))
                if not cand_id:
                    continue

                pk = fec_filer_ident(cand_id)

                cand_name = _clean(row.get("CAND_NAME", ""))
                last, first, suffix = parse_fec_name(cand_name)

                party = _clean(row.get("CAND_PTY_AFFILIATION", "")).upper()
                is_rep = party in {"REP", "R", "GOP"}
                is_dem = party in {"DEM", "D"}

                ici = _clean(row.get("CAND_ICI", "")).upper()
                incumbent = ici == "I"

                defaults = dict(
                    filer_type_cd="FEC_CAND",
                    filer_name=cand_name,
                    filer_persent_type_cd=party,
                    filer_name_last=last,
                    filer_name_first=first,
                    filer_name_suffix_cd=suffix,
                    republican=is_rep,
                    democrat=is_dem,
                    incumbent=incumbent,
                    committee_status_cd=_clean(row.get("CAND_STATUS", "")),
                    filer_jdi_cd=_clean(row.get("CAND_PCC", "")),
                    contest_seek_office_cd=_clean(row.get("CAND_OFFICE", "")),
                    contest_seek_office_district=_clean(row.get("CAND_OFFICE_DISTRICT", "")),
                    contest_seek_office_place=_clean(row.get("CAND_OFFICE_ST", "")),
                    filer_street_addr1=_clean(row.get("CAND_ST1", "")),
                    filer_street_addr2=_clean(row.get("CAND_ST2", "")),
                    filer_street_city=_clean(row.get("CAND_CITY", "")),
                    filer_street_state_cd=_clean(row.get("CAND_ST", "")),
                    filer_street_postal_code=_clean(row.get("CAND_ZIP", "")),
                )

                if dry_run:
                    continue

                _, was_created = Filer.objects.update_or_create(
                    filer_ident=pk,
                    defaults=defaults,
                )
                if was_created:
                    created += 1
                else:
                    updated += 1

        if dry_run:
            self.stdout.write(f"OK dry-run. rows_processed={processed}")
        else:
            self.stdout.write(f"Done. rows_processed={processed}, created={created}, updated={updated}")
