# TEC/management/commands/import_contributions.py

import csv
import time
from datetime import datetime
from decimal import Decimal

from django.core.management.base import BaseCommand

from TEC.models import Contributor, Contribution


BATCH_SIZE = 10000          # contribution inserts per bulk_create
LOG_INTERVAL = 15.0         # seconds between progress logs
REPORT_IDENT_CHUNK_SIZE = 5000  # report_info_ident chunk size for DB lookups


class Command(BaseCommand):
    help = "Fast import of TEC contributions/pledges CSV into Contribution model"

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to contributions CSV (cont_*.txt / pldg_*.txt)")

    def handle(self, *args, **options):
        csv_path = options["csv_path"]

        processed = 0
        contrib_inserted = 0
        skipped_missing_required = 0
        skipped_existing_report_rows = 0
        new_contributors = 0

        last_log = time.time()

        # cache: (canonical_name_key, addr1_key, city_key, state_key, postal_key) -> contributor_id
        contributor_cache = {}

        # pre-scan CSV for report_info_ident values, then load the subset that already exists in DB
        report_idents_in_file = self._collect_report_idents_from_csv(csv_path)
        existing_report_idents = self._fetch_existing_report_idents(report_idents_in_file)

        contrib_buffer = []

        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)

            for row in reader:
                processed += 1

                report_info_ident = (row.get("reportInfoIdent") or "").strip()

                if report_info_ident and report_info_ident in existing_report_idents:
                    skipped_existing_report_rows += 1
                    last_log = self._maybe_log_status(
                        processed,
                        contrib_inserted,
                        skipped_missing_required,
                        skipped_existing_report_rows,
                        new_contributors,
                        last_log,
                    )
                    continue

                contribution_info_id = (row.get("contributionInfoId") or "").strip()
                record_type = (row.get("recordType") or "").strip()
                filer_ident = (row.get("filerIdent") or "").strip()

                if not contribution_info_id or not record_type or not filer_ident:
                    skipped_missing_required += 1
                    last_log = self._maybe_log_status(
                        processed,
                        contrib_inserted,
                        skipped_missing_required,
                        skipped_existing_report_rows,
                        new_contributors,
                        last_log,
                    )
                    continue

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
                    report_info_ident=report_info_ident,
                    received_dt=self._parse_date(row.get("receivedDt")),
                    info_only_flag=(row.get("infoOnlyFlag") or "").strip(),
                    filer_id=filer_ident,

                    contribution_info_id=contribution_info_id,
                    contribution_dt=self._parse_date(row.get("contributionDt") or row.get("pledgeDt")),
                    contribution_amount=self._parse_decimal(
                        row.get("contributionAmount") or row.get("pledgeAmount")
                    ),
                    contribution_descr=(row.get("contributionDescr") or row.get("pledgeDescr") or "").strip(),

                    itemize_flag=(row.get("itemizeFlag") or "").strip(),
                    travel_flag=(row.get("travelFlag") or "").strip(),

                    contributor_id=contributor_id,
                )

                contrib_buffer.append(contrib_obj)

                if len(contrib_buffer) >= BATCH_SIZE:
                    Contribution.objects.bulk_create(
                        contrib_buffer,
                        ignore_conflicts=True,
                    )
                    contrib_inserted += len(contrib_buffer)
                    contrib_buffer.clear()

                last_log = self._maybe_log_status(
                    processed,
                    contrib_inserted,
                    skipped_missing_required,
                    skipped_existing_report_rows,
                    new_contributors,
                    last_log,
                )

        if contrib_buffer:
            Contribution.objects.bulk_create(
                contrib_buffer,
                ignore_conflicts=True,
            )
            contrib_inserted += len(contrib_buffer)
            contrib_buffer.clear()

        skipped_total = skipped_missing_required + skipped_existing_report_rows

        self.stdout.write(
            f"Done. rows_processed={processed}, "
            f"attempted_inserts={contrib_inserted}, "
            f"skipped_rows={skipped_total}, "
            f"skipped_missing_required={skipped_missing_required}, "
            f"skipped_existing_report_rows={skipped_existing_report_rows}, "
            f"existing_reports_in_db={len(existing_report_idents)}, "
            f"new_contributors={new_contributors}"
        )

    # helpers

    def _collect_report_idents_from_csv(self, csv_path):
        report_idents = set()
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                report_info_ident = (row.get("reportInfoIdent") or "").strip()
                if report_info_ident:
                    report_idents.add(report_info_ident)
        return report_idents

    def _fetch_existing_report_idents(self, report_idents):
        if not report_idents:
            return set()

        existing = set()
        report_idents_list = list(report_idents)

        for i in range(0, len(report_idents_list), REPORT_IDENT_CHUNK_SIZE):
            chunk = report_idents_list[i : i + REPORT_IDENT_CHUNK_SIZE]
            existing.update(
                Contribution.objects.filter(report_info_ident__in=chunk)
                .values_list("report_info_ident", flat=True)
                .distinct()
            )

        return existing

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
        inserted,
        skipped_missing_required,
        skipped_existing_report_rows,
        new_contributors,
        last_log,
    ):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            skipped_total = skipped_missing_required + skipped_existing_report_rows
            self.stdout.write(
                f"Progress: processed={processed}, "
                f"attempted_inserts={inserted}, skipped_rows={skipped_total}, "
                f"skipped_missing_required={skipped_missing_required}, "
                f"skipped_existing_report_rows={skipped_existing_report_rows}, "
                f"new_contributors={new_contributors}"
            )
            return now
        return last_log
