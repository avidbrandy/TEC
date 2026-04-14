# TEC/management/commands/import_contributions.py

import csv
import time
from datetime import datetime
from decimal import Decimal

from django.core.management.base import BaseCommand

from TEC.models import Contributor, Contribution


BATCH_SIZE = 10000          # contribution inserts per bulk_create
LOG_INTERVAL = 15.0         # seconds between progress logs


class Command(BaseCommand):
    help = "Fast import of TEC contributions/pledges CSV into Contribution model"

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to contributions CSV (cont_*.txt / pldg_*.txt)")

    def handle(self, *args, **options):
        csv_path = options["csv_path"]

        processed = 0
        attempted_inserts = 0
        inserted = 0
        skipped_rows = 0
        skipped_existing = 0
        skipped_duplicate_ids = 0
        new_contributors = 0

        last_log = time.time()

        # cache: (canonical_name_key, addr1_key, city_key, state_key, postal_key) -> contributor_id
        contributor_cache = {}

        # track contributionInfoId values seen in this import run (to skip duplicates in-file)
        seen_contribution_ids = set()

        contrib_buffer = []

        def flush_buffer():
            nonlocal inserted, skipped_existing
            if not contrib_buffer:
                return

            ids = [c.contribution_info_id for c in contrib_buffer]
            existing_ids = set(
                Contribution.objects.filter(contribution_info_id__in=ids).values_list("contribution_info_id", flat=True)
            )

            to_insert = []
            for c in contrib_buffer:
                if c.contribution_info_id in existing_ids:
                    skipped_existing += 1
                    continue
                to_insert.append(c)

            if to_insert:
                Contribution.objects.bulk_create(to_insert, batch_size=BATCH_SIZE)
                inserted += len(to_insert)

            contrib_buffer.clear()

        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)

            for row in reader:
                processed += 1

                contribution_info_id = (row.get("contributionInfoId") or "").strip()
                record_type = (row.get("recordType") or "").strip()
                filer_ident = (row.get("filerIdent") or "").strip()

                if not contribution_info_id or not record_type or not filer_ident:
                    skipped_rows += 1
                    last_log = self._maybe_log_status(
                        processed,
                        attempted_inserts,
                        inserted,
                        skipped_rows,
                        skipped_existing,
                        skipped_duplicate_ids,
                        new_contributors,
                        last_log,
                    )
                    continue

                if contribution_info_id in seen_contribution_ids:
                    skipped_duplicate_ids += 1
                    last_log = self._maybe_log_status(
                        processed,
                        attempted_inserts,
                        inserted,
                        skipped_rows,
                        skipped_existing,
                        skipped_duplicate_ids,
                        new_contributors,
                        last_log,
                    )
                    continue

                seen_contribution_ids.add(contribution_info_id)
                attempted_inserts += 1

                # resolve contributor (with caching, case-insensitive)
                key = self._contributor_key(row)
                contributor_id = contributor_cache.get(key)

                if contributor_id is None:
                    canonical_name = self._canonical_contributor_name(row)
                    defaults = self._contributor_defaults(row)
                    defaults["canonical_name"] = canonical_name

                    contributor_obj, created = Contributor.objects.get_or_create(
                        canonical_name=canonical_name,
                        contributor_street_addr1=defaults["contributor_street_addr1"],
                        contributor_street_city=defaults["contributor_street_city"],
                        contributor_street_state_cd=defaults["contributor_street_state_cd"],
                        contributor_street_postal_code=defaults["contributor_street_postal_code"],
                        defaults=defaults,
                    )
                    if created:
                        new_contributors += 1

                    contributor_id = contributor_obj.pk
                    contributor_cache[key] = contributor_id

                contrib_obj = Contribution(
                    record_type=record_type,
                    form_type_cd=(row.get("formTypeCd") or "").strip(),
                    sched_form_type_cd=(row.get("schedFormTypeCd") or "").strip(),
                    report_info_ident=(row.get("reportInfoIdent") or "").strip(),
                    received_dt=self._parse_date(row.get("receivedDt")),
                    info_only_flag=(row.get("infoOnlyFlag") or "").strip(),
                    filer_id=filer_ident,
                    contribution_info_id=contribution_info_id,
                    contribution_dt=self._parse_date(row.get("contributionDt") or row.get("pledgeDt")),
                    contribution_amount=self._parse_decimal(row.get("contributionAmount") or row.get("pledgeAmount")),
                    contribution_descr=(row.get("contributionDescr") or row.get("pledgeDescr") or "").strip(),
                    itemize_flag=(row.get("itemizeFlag") or "").strip(),
                    travel_flag=(row.get("travelFlag") or "").strip(),
                    contributor_id=contributor_id,
                )

                contrib_buffer.append(contrib_obj)

                if len(contrib_buffer) >= BATCH_SIZE:
                    flush_buffer()

                last_log = self._maybe_log_status(
                    processed,
                    attempted_inserts,
                    inserted,
                    skipped_rows,
                    skipped_existing,
                    skipped_duplicate_ids,
                    new_contributors,
                    last_log,
                )

        flush_buffer()

        self.stdout.write(
            "Done. "
            f"rows_processed={processed}, "
            f"attempted_inserts={attempted_inserts}, "
            f"inserted={inserted}, "
            f"skipped_rows={skipped_rows}, "
            f"skipped_existing={skipped_existing}, "
            f"skipped_duplicate_ids={skipped_duplicate_ids}, "
            f"new_contributors={new_contributors}"
        )

    # helpers

    def _parse_date(self, value):
        value = (value or "").strip()
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            return None

    def _parse_decimal(self, value):
        value = (value or "").strip()
        if not value:
            return None
        try:
            return Decimal(value)
        except Exception:
            return None

    def _canonical_contributor_name(self, row):
        org = (row.get("contributorNameOrganization") or row.get("pledgerNameOrganization") or "").strip()
        last = (row.get("contributorNameLast") or row.get("pledgerNameLast") or "").strip()
        first = (row.get("contributorNameFirst") or row.get("pledgerNameFirst") or "").strip()
        suffix = (row.get("contributorNameSuffixCd") or row.get("pledgerNameSuffixCd") or "").strip()
        prefix = (row.get("contributorNamePrefixCd") or row.get("pledgerNamePrefixCd") or "").strip()
        short = (row.get("contributorNameShort") or row.get("pledgerNameShort") or "").strip()

        if org:
            return org.upper()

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
            return name.upper()
        if short:
            return short.upper()
        return "UNKNOWN"

    def _contributor_key(self, row):
        # case-insensitive key aligned with canonical_name + address uniqueness
        def g(*keys):
            for k in keys:
                v = row.get(k)
                if v is not None and v != "":
                    return v.strip()
            return ""

        canonical_name = self._canonical_contributor_name(row)
        addr1 = g("contributorStreetAddr1", "pledgerStreetAddr1")
        city = g("contributorStreetCity", "pledgerStreetCity")
        state = g("contributorStreetStateCd", "pledgerStreetStateCd")
        postal = g("contributorStreetPostalCode", "pledgerStreetPostalCode")

        return (
            canonical_name.casefold(),
            addr1.casefold(),
            city.casefold(),
            state.casefold(),
            postal.casefold(),
        )

    def _contributor_defaults(self, row):
        def g(*keys):
            for k in keys:
                v = row.get(k)
                if v is not None and v != "":
                    return v.strip()
            return ""

        return {
            "contributor_persent_type_cd": g("contributorPersentTypeCd", "pledgerPersentTypeCd"),
            "contributor_name_organization": g("contributorNameOrganization", "pledgerNameOrganization"),
            "contributor_name_last": g("contributorNameLast", "pledgerNameLast"),
            "contributor_name_suffix_cd": g("contributorNameSuffixCd", "pledgerNameSuffixCd"),
            "contributor_name_first": g("contributorNameFirst", "pledgerNameFirst"),
            "contributor_name_prefix_cd": g("contributorNamePrefixCd", "pledgerNamePrefixCd"),
            "contributor_name_short": g("contributorNameShort", "pledgerNameShort"),

            "contributor_street_addr1": g("contributorStreetAddr1", "pledgerStreetAddr1"),
            "contributor_street_addr2": g("contributorStreetAddr2", "pledgerStreetAddr2"),
            "contributor_street_city": g("contributorStreetCity", "pledgerStreetCity"),
            "contributor_street_state_cd": g("contributorStreetStateCd", "pledgerStreetStateCd"),
            "contributor_street_county_cd": g("contributorStreetCountyCd", "pledgerStreetCountyCd"),
            "contributor_street_country_cd": g("contributorStreetCountryCd", "pledgerStreetCountryCd"),
            "contributor_street_postal_code": g("contributorStreetPostalCode", "pledgerStreetPostalCode"),
            "contributor_street_region": g("contributorStreetRegion", "pledgerStreetRegion"),

            "contributor_employer": g("contributorEmployer", "pledgerEmployer"),
            "contributor_occupation": g("contributorOccupation", "pledgerOccupation"),
            "contributor_job_title": g("contributorJobTitle", "pledgerJobTitle"),

            "contributor_pac_fein": g("contributorPacFein", "pledgerPacFein"),
            "contributor_oos_pac_flag": g("contributorOosPacFlag", "pledgerOosPacFlag"),

            "contributor_law_firm_name": g("contributorLawFirmName", "pledgerLawFirmName"),
            "contributor_spouse_law_firm_name": g("contributorSpouseLawFirmName", "pledgerSpouseLawFirmName"),
            "contributor_parent1_law_firm_name": g("contributorParent1LawFirmName", "pledgerParent1LawFirmName"),
            "contributor_parent2_law_firm_name": g("contributorParent2LawFirmName", "pledgerParent2LawFirmName"),
        }

    def _maybe_log_status(
        self,
        processed,
        attempted_inserts,
        inserted,
        skipped_rows,
        skipped_existing,
        skipped_duplicate_ids,
        new_contributors,
        last_log,
    ):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                "Progress: "
                f"processed={processed}, "
                f"attempted_inserts={attempted_inserts}, "
                f"inserted={inserted}, "
                f"skipped_rows={skipped_rows}, "
                f"skipped_existing={skipped_existing}, "
                f"skipped_duplicate_ids={skipped_duplicate_ids}, "
                f"new_contributors={new_contributors}"
            )
            return now
        return last_log
