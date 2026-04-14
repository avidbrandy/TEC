# TEC/management/commands/import_filers.py

import csv
import time

from django.core.management.base import BaseCommand

from TEC.models import Filer  


class Command(BaseCommand):
    help = "Import TEC filers.csv into Filer model"

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to filers CSV file")

    def handle(self, *args, **options):
        csv_path = options["csv_path"]

        created = 0
        updated = 0
        processed = 0

        last_log = time.time()
        log_interval = 15.0  # seconds

        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                processed += 1

                filer_ident = (row.get("filerIdent") or "").strip()
                if not filer_ident:
                    # still count as processed but skip DB write
                    self._maybe_log_status(processed, created, updated, last_log, log_interval)
                    continue

                defaults = {
                    "filer_type_cd": (row.get("filerTypeCd") or "").strip(),
                    "filer_name": (row.get("filerName") or "").strip(),

                    "unexpend_contrib_filer_flag": (row.get("unexpendContribFilerFlag") or "").strip(),
                    "modified_elect_cycle_flag": (row.get("modifiedElectCycleFlag") or "").strip(),
                    "filer_jdi_cd": (row.get("filerJdiCd") or "").strip(),
                    "committee_status_cd": (row.get("committeeStatusCd") or "").strip(),
                    "cta_seek_office_cd": (row.get("ctaSeekOfficeCd") or "").strip(),
                    "cta_seek_office_district": (row.get("ctaSeekOfficeDistrict") or "").strip(),
                    "cta_seek_office_place": (row.get("ctaSeekOfficePlace") or "").strip(),
                    "cta_seek_office_descr": (row.get("ctaSeekOfficeDescr") or "").strip(),
                    "cta_seek_office_county_cd": (row.get("ctaSeekOfficeCountyCd") or "").strip(),
                    "cta_seek_office_county_descr": (row.get("ctaSeekOfficeCountyDescr") or "").strip(),

                    "filer_persent_type_cd": (row.get("filerPersentTypeCd") or "").strip(),
                    "filer_name_organization": (row.get("filerNameOrganization") or "").strip(),
                    "filer_name_last": (row.get("filerNameLast") or "").strip(),
                    "filer_name_suffix_cd": (row.get("filerNameSuffixCd") or "").strip(),
                    "filer_name_first": (row.get("filerNameFirst") or "").strip(),
                    "filer_name_prefix_cd": (row.get("filerNamePrefixCd") or "").strip(),
                    "filer_name_short": (row.get("filerNameShort") or "").strip(),

                    "filer_street_addr1": (row.get("filerStreetAddr1") or "").strip(),
                    "filer_street_addr2": (row.get("filerStreetAddr2") or "").strip(),
                    "filer_street_city": (row.get("filerStreetCity") or "").strip(),
                    "filer_street_state_cd": (row.get("filerStreetStateCd") or "").strip(),
                    "filer_street_county_cd": (row.get("filerStreetCountyCd") or "").strip(),
                    "filer_street_country_cd": (row.get("filerStreetCountryCd") or "").strip(),
                    "filer_street_postal_code": (row.get("filerStreetPostalCode") or "").strip(),
                    "filer_street_region": (row.get("filerStreetRegion") or "").strip(),

                    "filer_mailing_addr1": (row.get("filerMailingAddr1") or "").strip(),
                    "filer_mailing_addr2": (row.get("filerMailingAddr2") or "").strip(),
                    "filer_mailing_city": (row.get("filerMailingCity") or "").strip(),
                    "filer_mailing_state_cd": (row.get("filerMailingStateCd") or "").strip(),
                    "filer_mailing_county_cd": (row.get("filerMailingCountyCd") or "").strip(),
                    "filer_mailing_country_cd": (row.get("filerMailingCountryCd") or "").strip(),
                    "filer_mailing_postal_code": (row.get("filerMailingPostalCode") or "").strip(),
                    "filer_mailing_region": (row.get("filerMailingRegion") or "").strip(),

                    "filer_primary_usa_phone_flag": (row.get("filerPrimaryUsaPhoneFlag") or "").strip(),
                    "filer_primary_phone_number": (row.get("filerPrimaryPhoneNumber") or "").strip(),
                    "filer_primary_phone_ext": (row.get("filerPrimaryPhoneExt") or "").strip(),

                    "filer_hold_office_cd": (row.get("filerHoldOfficeCd") or "").strip(),
                    "filer_hold_office_district": (row.get("filerHoldOfficeDistrict") or "").strip(),
                    "filer_hold_office_place": (row.get("filerHoldOfficePlace") or "").strip(),
                    "filer_hold_office_descr": (row.get("filerHoldOfficeDescr") or "").strip(),
                    "filer_hold_office_county_cd": (row.get("filerHoldOfficeCountyCd") or "").strip(),
                    "filer_hold_office_county_descr": (row.get("filerHoldOfficeCountyDescr") or "").strip(),

                    "filer_filerpers_status_cd": (row.get("filerFilerpersStatusCd") or "").strip(),
                    "filer_eff_start_dt": (row.get("filerEffStartDt") or "").strip(),
                    "filer_eff_stop_dt": (row.get("filerEffStopDt") or "").strip(),

                    "contest_seek_office_cd": (row.get("contestSeekOfficeCd") or "").strip(),
                    "contest_seek_office_district": (row.get("contestSeekOfficeDistrict") or "").strip(),
                    "contest_seek_office_place": (row.get("contestSeekOfficePlace") or "").strip(),
                    "contest_seek_office_descr": (row.get("contestSeekOfficeDescr") or "").strip(),
                    "contest_seek_office_county_cd": (row.get("contestSeekOfficeCountyCd") or "").strip(),
                    "contest_seek_office_county_descr": (row.get("contestSeekOfficeCountyDescr") or "").strip(),

                    "treas_persent_type_cd": (row.get("treasPersentTypeCd") or "").strip(),
                    "treas_name_organization": (row.get("treasNameOrganization") or "").strip(),
                    "treas_name_last": (row.get("treasNameLast") or "").strip(),
                    "treas_name_suffix_cd": (row.get("treasNameSuffixCd") or "").strip(),
                    "treas_name_first": (row.get("treasNameFirst") or "").strip(),
                    "treas_name_prefix_cd": (row.get("treasNamePrefixCd") or "").strip(),
                    "treas_name_short": (row.get("treasNameShort") or "").strip(),

                    "treas_street_addr1": (row.get("treasStreetAddr1") or "").strip(),
                    "treas_street_addr2": (row.get("treasStreetAddr2") or "").strip(),
                    "treas_street_city": (row.get("treasStreetCity") or "").strip(),
                    "treas_street_state_cd": (row.get("treasStreetStateCd") or "").strip(),
                    "treas_street_county_cd": (row.get("treasStreetCountyCd") or "").strip(),
                    "treas_street_country_cd": (row.get("treasStreetCountryCd") or "").strip(),
                    "treas_street_postal_code": (row.get("treasStreetPostalCode") or "").strip(),
                    "treas_street_region": (row.get("treasStreetRegion") or "").strip(),

                    "treas_mailing_addr1": (row.get("treasMailingAddr1") or "").strip(),
                    "treas_mailing_addr2": (row.get("treasMailingAddr2") or "").strip(),
                    "treas_mailing_city": (row.get("treasMailingCity") or "").strip(),
                    "treas_mailing_state_cd": (row.get("treasMailingStateCd") or "").strip(),
                    "treas_mailing_county_cd": (row.get("treasMailingCountyCd") or "").strip(),
                    "treas_mailing_country_cd": (row.get("treasMailingCountryCd") or "").strip(),
                    "treas_mailing_postal_code": (row.get("treasMailingPostalCode") or "").strip(),
                    "treas_mailing_region": (row.get("treasMailingRegion") or "").strip(),

                    "treas_primary_usa_phone_flag": (row.get("treasPrimaryUsaPhoneFlag") or "").strip(),
                    "treas_primary_phone_number": (row.get("treasPrimaryPhoneNumber") or "").strip(),
                    "treas_primary_phone_ext": (row.get("treasPrimaryPhoneExt") or "").strip(),

                    "treas_appointor_name_last": (row.get("treasAppointorNameLast") or "").strip(),
                    "treas_appointor_name_first": (row.get("treasAppointorNameFirst") or "").strip(),
                    "treas_filerpers_status_cd": (row.get("treasFilerpersStatusCd") or "").strip(),
                    "treas_eff_start_dt": (row.get("treasEffStartDt") or "").strip(),
                    "treas_eff_stop_dt": (row.get("treasEffStopDt") or "").strip(),

                    "assttreas_persent_type_cd": (row.get("assttreasPersentTypeCd") or "").strip(),
                    "assttreas_name_organization": (row.get("assttreasNameOrganization") or "").strip(),
                    "assttreas_name_last": (row.get("assttreasNameLast") or "").strip(),
                    "assttreas_name_suffix_cd": (row.get("assttreasNameSuffixCd") or "").strip(),
                    "assttreas_name_first": (row.get("assttreasNameFirst") or "").strip(),
                    "assttreas_name_prefix_cd": (row.get("assttreasNamePrefixCd") or "").strip(),
                    "assttreas_name_short": (row.get("assttreasNameShort") or "").strip(),

                    "assttreas_street_addr1": (row.get("assttreasStreetAddr1") or "").strip(),
                    "assttreas_street_addr2": (row.get("assttreasStreetAddr2") or "").strip(),
                    "assttreas_street_city": (row.get("assttreasStreetCity") or "").strip(),
                    "assttreas_street_state_cd": (row.get("assttreasStreetStateCd") or "").strip(),
                    "assttreas_street_county_cd": (row.get("assttreasStreetCountyCd") or "").strip(),
                    "assttreas_street_country_cd": (row.get("assttreasStreetCountryCd") or "").strip(),
                    "assttreas_street_postal_code": (row.get("assttreasStreetPostalCode") or "").strip(),
                    "assttreas_street_region": (row.get("assttreasStreetRegion") or "").strip(),

                    "assttreas_primary_usa_phone_flag": (row.get("assttreasPrimaryUsaPhoneFlag") or "").strip(),
                    "assttreas_primary_phone_number": (row.get("assttreasPrimaryPhoneNumber") or "").strip(),
                    "assttreas_primary_phone_ext": (row.get("assttreasPrimaryPhoneExt") or "").strip(),

                    "assttreas_appointor_name_last": (row.get("assttreasAppointorNameLast") or "").strip(),
                    "assttreas_appointor_name_first": (row.get("assttreasAppointorNameFirst") or "").strip(),

                    "chair_persent_type_cd": (row.get("chairPersentTypeCd") or "").strip(),
                    "chair_name_organization": (row.get("chairNameOrganization") or "").strip(),
                    "chair_name_last": (row.get("chairNameLast") or "").strip(),
                    "chair_name_suffix_cd": (row.get("chairNameSuffixCd") or "").strip(),
                    "chair_name_first": (row.get("chairNameFirst") or "").strip(),
                    "chair_name_prefix_cd": (row.get("chairNamePrefixCd") or "").strip(),
                    "chair_name_short": (row.get("chairNameShort") or "").strip(),

                    "chair_street_addr1": (row.get("chairStreetAddr1") or "").strip(),
                    "chair_street_addr2": (row.get("chairStreetAddr2") or "").strip(),
                    "chair_street_city": (row.get("chairStreetCity") or "").strip(),
                    "chair_street_state_cd": (row.get("chairStreetStateCd") or "").strip(),
                    "chair_street_county_cd": (row.get("chairStreetCountyCd") or "").strip(),
                    "chair_street_country_cd": (row.get("chairStreetCountryCd") or "").strip(),
                    "chair_street_postal_code": (row.get("chairStreetPostalCode") or "").strip(),
                    "chair_street_region": (row.get("chairStreetRegion") or "").strip(),

                    "chair_mailing_addr1": (row.get("chairMailingAddr1") or "").strip(),
                    "chair_mailing_addr2": (row.get("chairMailingAddr2") or "").strip(),
                    "chair_mailing_city": (row.get("chairMailingCity") or "").strip(),
                    "chair_mailing_state_cd": (row.get("chairMailingStateCd") or "").strip(),
                    "chair_mailing_county_cd": (row.get("chairMailingCountyCd") or "").strip(),
                    "chair_mailing_country_cd": (row.get("chairMailingCountryCd") or "").strip(),
                    "chair_mailing_postal_code": (row.get("chairMailingPostalCode") or "").strip(),
                    "chair_mailing_region": (row.get("chairMailingRegion") or "").strip(),

                    "chair_primary_usa_phone_flag": (row.get("chairPrimaryUsaPhoneFlag") or "").strip(),
                    "chair_primary_phone_number": (row.get("chairPrimaryPhoneNumber") or "").strip(),
                    "chair_primary_phone_ext": (row.get("chairPrimaryPhoneExt") or "").strip(),
                }

                obj, was_created = Filer.objects.update_or_create(
                    filer_ident=filer_ident,
                    defaults=defaults,
                )
                if was_created:
                    created += 1
                else:
                    updated += 1

                last_log = self._maybe_log_status(
                    processed,
                    created,
                    updated,
                    last_log,
                    log_interval,
                )

        # final summary
        self.stdout.write(
            f"Done. Rows processed: {processed}, filers created: {created}, filers updated: {updated}"
        )

    def _maybe_log_status(self, processed, created, updated, last_log, interval):
        now = time.time()
        if now - last_log >= interval:
            self.stdout.write(
                f"Progress: processed={processed}, created={created}, updated={updated}"
            )
            return now
        return last_log
