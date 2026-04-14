# TEC/management/commands/import_expenditures.py

import csv
import time
from datetime import datetime
from decimal import Decimal

from django.core.management.base import BaseCommand

from TEC.models import Expenditure 

BATCH_SIZE = 10000
LOG_INTERVAL = 15.0  # seconds


class Command(BaseCommand):
    help = "Fast import of TEC expenditures CSV into Expenditure model"

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to expenditures CSV (expn_*.txt)")

    def handle(self, *args, **options):
        csv_path = options["csv_path"]

        processed = 0
        inserted = 0
        skipped = 0

        last_log = time.time()
        buffer = []

        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)

            for row in reader:
                processed += 1

                record_type = (row.get("recordType") or "").strip()
                form_type_cd = (row.get("formTypeCd") or "").strip()
                sched_form_type_cd = (row.get("schedFormTypeCd") or "").strip()
                report_info_ident = (row.get("reportInfoIdent") or "").strip()
                received_dt = self._parse_date(row.get("receivedDt"))
                info_only_flag = (row.get("infoOnlyFlag") or "").strip()
                filer_ident = (row.get("filerIdent") or "").strip()
                expend_info_id = (row.get("expendInfoId") or "").strip()

                if not (record_type and filer_ident and expend_info_id):
                    skipped += 1
                    last_log = self._maybe_log_status(processed, inserted, skipped, last_log)
                    continue

                expend_dt = self._parse_date(row.get("expendDt"))
                expend_amount = self._parse_decimal(row.get("expendAmount"))
                expend_descr = (row.get("expendDescr") or "").strip()
                expend_cat_cd = (row.get("expendCatCd") or "").strip()
                expend_cat_descr = (row.get("expendCatDescr") or "").strip()

                itemize_flag = (row.get("itemizeFlag") or "").strip()
                travel_flag = (row.get("travelFlag") or "").strip()
                political_expend_cd = (row.get("politicalExpendCd") or "").strip()
                reimburse_intended_flag = (row.get("reimburseIntendedFlag") or "").strip()
                src_corp_contrib_flag = (row.get("srcCorpContribFlag") or "").strip()
                capital_livingexp_flag = (row.get("capitalLivingexpFlag") or "").strip()

                payee_persent_type_cd = (row.get("payeePersentTypeCd") or "").strip()
                payee_name_organization = (row.get("payeeNameOrganization") or "").strip()
                payee_name_last = (row.get("payeeNameLast") or "").strip()
                payee_name_suffix_cd = (row.get("payeeNameSuffixCd") or "").strip()
                payee_name_first = (row.get("payeeNameFirst") or "").strip()
                payee_name_prefix_cd = (row.get("payeeNamePrefixCd") or "").strip()
                payee_name_short = (row.get("payeeNameShort") or "").strip()

                payee_street_addr1 = (row.get("payeeStreetAddr1") or "").strip()
                payee_street_addr2 = (row.get("payeeStreetAddr2") or "").strip()
                payee_street_city = (row.get("payeeStreetCity") or "").strip()
                payee_street_state_cd = (row.get("payeeStreetStateCd") or "").strip()
                payee_street_county_cd = (row.get("payeeStreetCountyCd") or "").strip()
                payee_street_country_cd = (row.get("payeeStreetCountryCd") or "").strip()
                payee_street_postal_code = (row.get("payeeStreetPostalCode") or "").strip()
                payee_street_region = (row.get("payeeStreetRegion") or "").strip()

                credit_card_issuer = (row.get("creditCardIssuer") or "").strip()
                repayment_dt = self._parse_date(row.get("repaymentDt"))

                obj = Expenditure(
                    record_type=record_type,
                    form_type_cd=form_type_cd,
                    sched_form_type_cd=sched_form_type_cd,
                    report_info_ident=report_info_ident,
                    received_dt=received_dt,
                    info_only_flag=info_only_flag,
                    filer_id=filer_ident,

                    expend_info_id=expend_info_id,
                    expend_dt=expend_dt,
                    expend_amount=expend_amount,
                    expend_descr=expend_descr,
                    expend_cat_cd=expend_cat_cd,
                    expend_cat_descr=expend_cat_descr,

                    itemize_flag=itemize_flag,
                    travel_flag=travel_flag,
                    political_expend_cd=political_expend_cd,
                    reimburse_intended_flag=reimburse_intended_flag,
                    src_corp_contrib_flag=src_corp_contrib_flag,
                    capital_livingexp_flag=capital_livingexp_flag,

                    payee_persent_type_cd=payee_persent_type_cd,
                    payee_name_organization=payee_name_organization,
                    payee_name_last=payee_name_last,
                    payee_name_suffix_cd=payee_name_suffix_cd,
                    payee_name_first=payee_name_first,
                    payee_name_prefix_cd=payee_name_prefix_cd,
                    payee_name_short=payee_name_short,

                    payee_street_addr1=payee_street_addr1,
                    payee_street_addr2=payee_street_addr2,
                    payee_street_city=payee_street_city,
                    payee_street_state_cd=payee_street_state_cd,
                    payee_street_county_cd=payee_street_county_cd,
                    payee_street_country_cd=payee_street_country_cd,
                    payee_street_postal_code=payee_street_postal_code,
                    payee_street_region=payee_street_region,

                    credit_card_issuer=credit_card_issuer,
                    repayment_dt=repayment_dt,
                )

                buffer.append(obj)

                if len(buffer) >= BATCH_SIZE:
                    Expenditure.objects.bulk_create(buffer, ignore_conflicts=True)
                    inserted += len(buffer)
                    buffer.clear()

                last_log = self._maybe_log_status(processed, inserted, skipped, last_log)

        if buffer:
            Expenditure.objects.bulk_create(buffer, ignore_conflicts=True)
            inserted += len(buffer)
            buffer.clear()

        self.stdout.write(
            f"Done. rows_processed={processed}, attempted_inserts={inserted}, skipped_rows={skipped}"
        )

    def _parse_date(self, value):
        value = (value or "").strip()
        if not value:
            return None
        # TEC dates are YYYYMMDD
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

    def _maybe_log_status(self, processed, inserted, skipped, last_log):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                f"Progress: processed={processed}, attempted_inserts={inserted}, skipped_rows={skipped}"
            )
            return now
        return last_log
