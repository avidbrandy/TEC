# TEC/management/commands/fix_duplicate_contributions.py

import time

from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import Q
from django.db.models.functions import Upper
from django.core.exceptions import FieldDoesNotExist

from TEC.models import Contribution, Contributor


LOG_INTERVAL = 15.0       # seconds between progress logs
DELETE_BATCH_SIZE = 5000  # how many rows to delete per batch


def qn(name: str) -> str:
    return connection.ops.quote_name(name)


def model_col(model, field_name: str) -> str:
    try:
        return model._meta.get_field(field_name).column
    except FieldDoesNotExist:
        raise RuntimeError(f"Model field not found: {model.__name__}.{field_name}")


class Command(BaseCommand):
    help = """Remove duplicate contributions.
    1) Deletes correction/summary forms when a matching base contribution exists:
       - CORCOH     -> COH, COHSS, JCOH
       - COHSS      -> COH
       - DAILYCCOH  -> COH
       - CORDAILYCC -> COH
       - CORPAC     -> MPAC, SPAC, GPAC
       - SPACSS     -> SPAC, JSPAC
       - DAILYCPA   -> SPAC
       - CORLEG     -> LEG
    2) Deletes info-only rows (info_only_flag='Y') when a matching non-info-only row exists
       for the same form_type_cd and core transaction keys.
    3) Deletes exact duplicates within the same form_type_cd (keeps lowest id).
    4) COH/COHSS near-duplicate cleanup (keeps best row per signature):
       - COH: within report_info_ident; prefers non-empty contribution_descr, then latest received_dt.
       - COHSS: across reports; prefers non-empty contribution_descr, then latest received_dt.

    Match keys never require contributor_id. Contributor identity is matched by:
      UPPER(contributor.canonical_name) + UPPER(contributor.contributor_street_city)
    plus filer_id, record_type, contribution_amount, contribution_dt (and flags where relevant).
    """

    DELETE_PREFIXES = (
        "CORCOH",
        "COHSS",
        "DAILYCCOH",
        "CORDAILYCC",
        "CORPAC",
        "SPACSS",
        "DAILYCPA",
        "CORLEG",
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--filer-id",
            type=str,
            default=None,
            help="Limit fixup to a single filer_id (optional)",
        )

        # Optional scope flags (if any are provided, only those are processed in step (1))
        parser.add_argument("--CORCOH", action="store_true")
        parser.add_argument("--COHSS", action="store_true")
        parser.add_argument("--DAILYCCOH", action="store_true")
        parser.add_argument("--CORDAILYCC", action="store_true")
        parser.add_argument("--CORPAC", action="store_true")
        parser.add_argument("--SPACSS", action="store_true")
        parser.add_argument("--DAILYCPA", action="store_true")
        parser.add_argument("--CORLEG", action="store_true")

    def handle(self, *args, **options):
        filer_id_filter = options.get("filer_id")

        only_corcoh = bool(options.get("CORCOH"))
        only_cohss = bool(options.get("COHSS"))
        only_dailyccoh = bool(options.get("DAILYCCOH"))
        only_cordailycc = bool(options.get("CORDAILYCC"))
        only_corpac = bool(options.get("CORPAC"))
        only_spacss = bool(options.get("SPACSS"))
        only_dailycpa = bool(options.get("DAILYCPA"))
        only_corleg = bool(options.get("CORLEG"))

        any_scope = (
            only_corcoh
            or only_cohss
            or only_dailyccoh
            or only_cordailycc
            or only_corpac
            or only_spacss
            or only_dailycpa
            or only_corleg
        )

        # Step (1) candidates: only deleting-side prefixes (optionally scoped)
        if any_scope:
            cond = Q()
            if only_corcoh:
                cond |= Q(form_type_cd__startswith="CORCOH")
            if only_cohss:
                cond |= Q(form_type_cd__startswith="COHSS")
            if only_dailyccoh:
                cond |= Q(form_type_cd__startswith="DAILYCCOH")
            if only_cordailycc:
                cond |= Q(form_type_cd__startswith="CORDAILYCC")
            if only_corpac:
                cond |= Q(form_type_cd__startswith="CORPAC")
            if only_spacss:
                cond |= Q(form_type_cd__startswith="SPACSS")
            if only_dailycpa:
                cond |= Q(form_type_cd__startswith="DAILYCPA")
            if only_corleg:
                cond |= Q(form_type_cd__startswith="CORLEG")
        else:
            cond = Q()
            for pfx in self.DELETE_PREFIXES:
                cond |= Q(form_type_cd__startswith=pfx)

        cand_qs = Contribution.objects.filter(cond).select_related("contributor")

        if filer_id_filter:
            cand_qs = cand_qs.filter(filer_id=filer_id_filter)

        total_cand = cand_qs.count()

        processed = 0
        marked_for_delete = 0
        actually_deleted = 0
        last_log = time.time()

        delete_ids = []

        for c in cand_qs.iterator(chunk_size=2000):
            processed += 1

            ft = (c.form_type_cd or "").strip().upper()
            base_forms = self._base_forms_for_deleting_type(ft)

            if not base_forms:
                last_log = self._maybe_log(
                    processed,
                    total_cand,
                    marked_for_delete,
                    actually_deleted,
                    last_log,
                )
                continue

            contrib = getattr(c, "contributor", None)
            canon = (getattr(contrib, "canonical_name", "") or "").strip()
            city = (getattr(contrib, "contributor_street_city", "") or "").strip()
            canon_u = canon.upper()
            city_u = city.upper()

            if (
                not c.contribution_dt
                or c.contribution_amount is None
                or not c.filer_id
                or not c.record_type
                or not canon_u
                or not city_u
            ):
                last_log = self._maybe_log(
                    processed,
                    total_cand,
                    marked_for_delete,
                    actually_deleted,
                    last_log,
                )
                continue

            has_base = False
            for base_form in base_forms:
                base_qs = (
                    self._base_qs(base_form)
                    .select_related("contributor")
                    .annotate(
                        _canon_u=Upper("contributor__canonical_name"),
                        _city_u=Upper("contributor__contributor_street_city"),
                    )
                    .filter(
                        filer_id=c.filer_id,
                        record_type=c.record_type,
                        contribution_amount=c.contribution_amount,
                        contribution_dt=c.contribution_dt,
                        _canon_u=canon_u,
                        _city_u=city_u,
                    )
                )
                if base_qs.exists():
                    has_base = True
                    break

            if has_base:
                delete_ids.append(c.id)
                marked_for_delete += 1

            if len(delete_ids) >= DELETE_BATCH_SIZE:
                deleted, _ = Contribution.objects.filter(id__in=delete_ids).delete()
                actually_deleted += deleted
                delete_ids.clear()

            last_log = self._maybe_log(
                processed,
                total_cand,
                marked_for_delete,
                actually_deleted,
                last_log,
            )

        if delete_ids:
            deleted, _ = Contribution.objects.filter(id__in=delete_ids).delete()
            actually_deleted += deleted
            delete_ids.clear()

        # Step (2): info-only dedupe across ALL transaction types (COH included), same form_type_cd.
        info_only_deleted = self._delete_info_only_dupes_sql(filer_id_filter=filer_id_filter)

        # Step (3): exact duplicate collapse within the same form_type_cd (COH included).
        exact_dupes_deleted = self._delete_exact_dupes_sql(filer_id_filter=filer_id_filter)

        # Step (4): COH/COHSS near-duplicate cleanup for cases where sched/report/received/descr differ.
        coh_near_dupes_deleted = self._delete_coh_cohss_near_dupes_sql(filer_id_filter=filer_id_filter)

        self.stdout.write(
            "Done. "
            f"step1_candidates_scanned={processed}/{total_cand}, "
            f"step1_marked_for_delete={marked_for_delete}, "
            f"step1_deleted={actually_deleted}, "
            f"step2_info_only_deleted={info_only_deleted}, "
            f"step3_exact_dupes_deleted={exact_dupes_deleted}, "
            f"step4_coh_cohss_near_dupes_deleted={coh_near_dupes_deleted}"
        )

    def _delete_info_only_dupes_sql(self, filer_id_filter=None) -> int:
        """
        Delete rows where info_only_flag='Y' and there exists a matching row with info_only_flag != 'Y'
        for the same form_type_cd and core transaction keys.
        """
        c_table = Contribution._meta.db_table
        c_pk = Contribution._meta.pk.column
        c_filer = model_col(Contribution, "filer")
        c_contrib_fk = model_col(Contribution, "contributor")
        c_record_type = model_col(Contribution, "record_type")
        c_form = model_col(Contribution, "form_type_cd")
        c_contrib_dt = model_col(Contribution, "contribution_dt")
        c_amount = model_col(Contribution, "contribution_amount")
        c_info = model_col(Contribution, "info_only_flag")
        c_itemize = model_col(Contribution, "itemize_flag")
        c_travel = model_col(Contribution, "travel_flag")

        p_table = Contributor._meta.db_table
        p_pk = Contributor._meta.pk.column
        p_canon = model_col(Contributor, "canonical_name")
        p_city = model_col(Contributor, "contributor_street_city")

        qt = qn(c_table)
        qpk = qn(c_pk)
        qfiler = qn(c_filer)
        qcfk = qn(c_contrib_fk)
        qrec = qn(c_record_type)
        qform = qn(c_form)
        qcdt = qn(c_contrib_dt)
        qamt = qn(c_amount)
        qinfo = qn(c_info)
        qitem = qn(c_itemize)
        qtrav = qn(c_travel)

        qp = qn(p_table)
        qppk = qn(p_pk)
        qpcanon = qn(p_canon)
        qpcity = qn(p_city)

        where_filer = ""
        params = []
        if filer_id_filter:
            where_filer = f" AND t.{qfiler} = %s"
            params.append(filer_id_filter)

        sql = f"""
        DELETE FROM {qt} t
        USING {qp} pt
        WHERE pt.{qppk} = t.{qcfk}
          AND UPPER(COALESCE(t.{qinfo}, '')) = 'Y'
          AND t.{qfiler} IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcanon}), '') IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcity}), '') IS NOT NULL
          AND t.{qcdt} IS NOT NULL
          AND t.{qamt} IS NOT NULL
          {where_filer}
          AND EXISTS (
            SELECT 1
            FROM {qt} u
            JOIN {qp} pu ON pu.{qppk} = u.{qcfk}
            WHERE u.{qpk} <> t.{qpk}
              AND u.{qfiler} = t.{qfiler}
              AND UPPER(COALESCE(TRIM(pu.{qpcanon}), '')) = UPPER(COALESCE(TRIM(pt.{qpcanon}), ''))
              AND UPPER(COALESCE(TRIM(pu.{qpcity}), '')) = UPPER(COALESCE(TRIM(pt.{qpcity}), ''))
              AND u.{qrec} = t.{qrec}
              AND u.{qform} = t.{qform}
              AND u.{qcdt} IS NOT DISTINCT FROM t.{qcdt}
              AND u.{qamt} IS NOT DISTINCT FROM t.{qamt}
              AND u.{qitem} IS NOT DISTINCT FROM t.{qitem}
              AND u.{qtrav} IS NOT DISTINCT FROM t.{qtrav}
              AND UPPER(COALESCE(u.{qinfo}, '')) <> 'Y'
          )
        """
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return int(cursor.rowcount or 0)

    def _delete_exact_dupes_sql(self, filer_id_filter=None) -> int:
        """
        Delete exact duplicates within the same form_type_cd (keeps lowest id).
        Exact signature includes received_dt and info_only_flag.
        """
        c_table = Contribution._meta.db_table
        c_pk = Contribution._meta.pk.column
        c_filer = model_col(Contribution, "filer")
        c_contrib_fk = model_col(Contribution, "contributor")
        c_record_type = model_col(Contribution, "record_type")
        c_form = model_col(Contribution, "form_type_cd")
        c_sched = model_col(Contribution, "sched_form_type_cd")
        c_report = model_col(Contribution, "report_info_ident")
        c_received = model_col(Contribution, "received_dt")
        c_info = model_col(Contribution, "info_only_flag")
        c_contrib_dt = model_col(Contribution, "contribution_dt")
        c_amount = model_col(Contribution, "contribution_amount")
        c_itemize = model_col(Contribution, "itemize_flag")
        c_travel = model_col(Contribution, "travel_flag")
        c_descr = model_col(Contribution, "contribution_descr")

        p_table = Contributor._meta.db_table
        p_pk = Contributor._meta.pk.column
        p_canon = model_col(Contributor, "canonical_name")
        p_city = model_col(Contributor, "contributor_street_city")

        qt = qn(c_table)
        qpk = qn(c_pk)
        qfiler = qn(c_filer)
        qcfk = qn(c_contrib_fk)
        qrec = qn(c_record_type)
        qform = qn(c_form)
        qsched = qn(c_sched)
        qrep = qn(c_report)
        qrcv = qn(c_received)
        qinfo = qn(c_info)
        qcdt = qn(c_contrib_dt)
        qamt = qn(c_amount)
        qitem = qn(c_itemize)
        qtrav = qn(c_travel)
        qdesc = qn(c_descr)

        qp = qn(p_table)
        qppk = qn(p_pk)
        qpcanon = qn(p_canon)
        qpcity = qn(p_city)

        where_filer = ""
        params = []
        if filer_id_filter:
            where_filer = f" AND t.{qfiler} = %s"
            params.append(filer_id_filter)

        sql = f"""
        WITH d AS (
            SELECT
                t.{qpk} AS id,
                ROW_NUMBER() OVER (
                    PARTITION BY
                        t.{qfiler},
                        UPPER(COALESCE(TRIM(p.{qpcanon}), '')),
                        UPPER(COALESCE(TRIM(p.{qpcity}), '')),
                        t.{qrec},
                        t.{qform},
                        t.{qsched},
                        t.{qrep},
                        t.{qrcv},
                        t.{qcdt},
                        t.{qamt},
                        t.{qinfo},
                        t.{qitem},
                        t.{qtrav},
                        t.{qdesc}
                    ORDER BY t.{qpk}
                ) AS rn
            FROM {qt} t
            JOIN {qp} p ON p.{qppk} = t.{qcfk}
            WHERE t.{qfiler} IS NOT NULL
              AND NULLIF(TRIM(p.{qpcanon}), '') IS NOT NULL
              AND NULLIF(TRIM(p.{qpcity}), '') IS NOT NULL
              AND t.{qcdt} IS NOT NULL
              AND t.{qamt} IS NOT NULL
              {where_filer}
        )
        DELETE FROM {qt}
        WHERE {qpk} IN (SELECT id FROM d WHERE rn > 1)
        """

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return int(cursor.rowcount or 0)

    def _delete_coh_cohss_near_dupes_sql(self, filer_id_filter=None) -> int:
        """
        COH / COHSS duplicate cleanup beyond exact-duplicate collapse.
        """
        c_table = Contribution._meta.db_table
        c_pk = Contribution._meta.pk.column

        c_filer = model_col(Contribution, "filer")
        c_contrib_fk = model_col(Contribution, "contributor")
        c_record_type = model_col(Contribution, "record_type")
        c_form = model_col(Contribution, "form_type_cd")
        c_report = model_col(Contribution, "report_info_ident")
        c_received = model_col(Contribution, "received_dt")
        c_contrib_dt = model_col(Contribution, "contribution_dt")
        c_amount = model_col(Contribution, "contribution_amount")
        c_info = model_col(Contribution, "info_only_flag")
        c_itemize = model_col(Contribution, "itemize_flag")
        c_travel = model_col(Contribution, "travel_flag")
        c_descr = model_col(Contribution, "contribution_descr")

        p_table = Contributor._meta.db_table
        p_pk = Contributor._meta.pk.column
        p_canon = model_col(Contributor, "canonical_name")
        p_city = model_col(Contributor, "contributor_street_city")

        qt = qn(c_table)
        qpk = qn(c_pk)
        qfiler = qn(c_filer)
        qcfk = qn(c_contrib_fk)
        qrec = qn(c_record_type)
        qform = qn(c_form)
        qrep = qn(c_report)
        qrcv = qn(c_received)
        qcdt = qn(c_contrib_dt)
        qamt = qn(c_amount)
        qinfo = qn(c_info)
        qitem = qn(c_itemize)
        qtrav = qn(c_travel)
        qdesc = qn(c_descr)

        qp = qn(p_table)
        qppk = qn(p_pk)
        qpcanon = qn(p_canon)
        qpcity = qn(p_city)

        where_filer = ""
        params = []
        if filer_id_filter:
            where_filer = f" AND t.{qfiler} = %s"
            params.append(filer_id_filter)

        deleted_total = 0

        # (A) COH: delete blank-descr rows when a matching non-blank-descr row exists (within report).
        sql_coh_blank = f"""
        DELETE FROM {qt} t
        USING {qp} pt
        WHERE pt.{qppk} = t.{qcfk}
          AND UPPER(COALESCE(t.{qform}, '')) = 'COH'
          AND NULLIF(TRIM(t.{qdesc}), '') IS NULL
          AND t.{qfiler} IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcanon}), '') IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcity}), '') IS NOT NULL
          AND t.{qcdt} IS NOT NULL
          AND t.{qamt} IS NOT NULL
          {where_filer}
          AND EXISTS (
            SELECT 1
            FROM {qt} u
            JOIN {qp} pu ON pu.{qppk} = u.{qcfk}
            WHERE u.{qpk} <> t.{qpk}
              AND UPPER(COALESCE(u.{qform}, '')) = 'COH'
              AND u.{qfiler} = t.{qfiler}
              AND UPPER(COALESCE(TRIM(pu.{qpcanon}), '')) = UPPER(COALESCE(TRIM(pt.{qpcanon}), ''))
              AND UPPER(COALESCE(TRIM(pu.{qpcity}), '')) = UPPER(COALESCE(TRIM(pt.{qpcity}), ''))
              AND u.{qrec} = t.{qrec}
              AND u.{qrep} = t.{qrep}
              AND u.{qcdt} IS NOT DISTINCT FROM t.{qcdt}
              AND u.{qamt} IS NOT DISTINCT FROM t.{qamt}
              AND u.{qitem} IS NOT DISTINCT FROM t.{qitem}
              AND u.{qtrav} IS NOT DISTINCT FROM t.{qtrav}
              AND NULLIF(TRIM(u.{qdesc}), '') IS NOT NULL
          )
        """

        # (B) COH: collapse remaining duplicates where all descr are blank (within report).
        sql_coh_all_blank = f"""
        WITH d AS (
            SELECT
                t.{qpk} AS id,
                ROW_NUMBER() OVER (
                    PARTITION BY
                        t.{qfiler},
                        UPPER(COALESCE(TRIM(p.{qpcanon}), '')),
                        UPPER(COALESCE(TRIM(p.{qpcity}), '')),
                        t.{qrec},
                        t.{qrep},
                        t.{qcdt},
                        t.{qamt},
                        t.{qitem},
                        t.{qtrav}
                    ORDER BY
                        CASE WHEN UPPER(COALESCE(t.{qinfo}, '')) = 'Y' THEN 1 ELSE 0 END,
                        t.{qrcv} DESC NULLS LAST,
                        t.{qpk}
                ) AS rn
            FROM {qt} t
            JOIN {qp} p ON p.{qppk} = t.{qcfk}
            WHERE UPPER(COALESCE(t.{qform}, '')) = 'COH'
              AND NULLIF(TRIM(t.{qdesc}), '') IS NULL
              AND t.{qfiler} IS NOT NULL
              AND NULLIF(TRIM(p.{qpcanon}), '') IS NOT NULL
              AND NULLIF(TRIM(p.{qpcity}), '') IS NOT NULL
              AND t.{qcdt} IS NOT NULL
              AND t.{qamt} IS NOT NULL
              {where_filer}
        )
        DELETE FROM {qt}
        WHERE {qpk} IN (SELECT id FROM d WHERE rn > 1)
        """

        # (C) COHSS: delete blank-descr rows when a matching non-blank-descr row exists (across reports).
        sql_cohss_blank = f"""
        DELETE FROM {qt} t
        USING {qp} pt
        WHERE pt.{qppk} = t.{qcfk}
          AND UPPER(COALESCE(t.{qform}, '')) LIKE 'COHSS%%'
          AND NULLIF(TRIM(t.{qdesc}), '') IS NULL
          AND t.{qfiler} IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcanon}), '') IS NOT NULL
          AND NULLIF(TRIM(pt.{qpcity}), '') IS NOT NULL
          AND t.{qcdt} IS NOT NULL
          AND t.{qamt} IS NOT NULL
          {where_filer}
          AND EXISTS (
            SELECT 1
            FROM {qt} u
            JOIN {qp} pu ON pu.{qppk} = u.{qcfk}
            WHERE u.{qpk} <> t.{qpk}
              AND UPPER(COALESCE(u.{qform}, '')) LIKE 'COHSS%%'
              AND u.{qfiler} = t.{qfiler}
              AND UPPER(COALESCE(TRIM(pu.{qpcanon}), '')) = UPPER(COALESCE(TRIM(pt.{qpcanon}), ''))
              AND UPPER(COALESCE(TRIM(pu.{qpcity}), '')) = UPPER(COALESCE(TRIM(pt.{qpcity}), ''))
              AND u.{qrec} = t.{qrec}
              AND u.{qcdt} IS NOT DISTINCT FROM t.{qcdt}
              AND u.{qamt} IS NOT DISTINCT FROM t.{qamt}
              AND u.{qitem} IS NOT DISTINCT FROM t.{qitem}
              AND u.{qtrav} IS NOT DISTINCT FROM t.{qtrav}
              AND NULLIF(TRIM(u.{qdesc}), '') IS NOT NULL
          )
        """

        # (D) COHSS: collapse remaining duplicates where all descr are blank (across reports).
        sql_cohss_all_blank = f"""
        WITH d AS (
            SELECT
                t.{qpk} AS id,
                ROW_NUMBER() OVER (
                    PARTITION BY
                        t.{qfiler},
                        UPPER(COALESCE(TRIM(p.{qpcanon}), '')),
                        UPPER(COALESCE(TRIM(p.{qpcity}), '')),
                        t.{qrec},
                        UPPER(COALESCE(t.{qform}, '')),
                        t.{qcdt},
                        t.{qamt},
                        t.{qitem},
                        t.{qtrav}
                    ORDER BY
                        CASE WHEN UPPER(COALESCE(t.{qinfo}, '')) = 'Y' THEN 1 ELSE 0 END,
                        t.{qrcv} DESC NULLS LAST,
                        t.{qrep} DESC NULLS LAST,
                        t.{qpk}
                ) AS rn
            FROM {qt} t
            JOIN {qp} p ON p.{qppk} = t.{qcfk}
            WHERE UPPER(COALESCE(t.{qform}, '')) LIKE 'COHSS%%'
              AND NULLIF(TRIM(t.{qdesc}), '') IS NULL
              AND t.{qfiler} IS NOT NULL
              AND NULLIF(TRIM(p.{qpcanon}), '') IS NOT NULL
              AND NULLIF(TRIM(p.{qpcity}), '') IS NOT NULL
              AND t.{qcdt} IS NOT NULL
              AND t.{qamt} IS NOT NULL
              {where_filer}
        )
        DELETE FROM {qt}
        WHERE {qpk} IN (SELECT id FROM d WHERE rn > 1)
        """

        with connection.cursor() as cursor:
            cursor.execute(sql_coh_blank, params)
            deleted_total += int(cursor.rowcount or 0)

            cursor.execute(sql_coh_all_blank, params)
            deleted_total += int(cursor.rowcount or 0)

            cursor.execute(sql_cohss_blank, params)
            deleted_total += int(cursor.rowcount or 0)

            cursor.execute(sql_cohss_all_blank, params)
            deleted_total += int(cursor.rowcount or 0)

        return deleted_total

    def _base_forms_for_deleting_type(self, form_type_cd: str):
        if form_type_cd.startswith("CORCOH"):
            return ["COH", "COHSS", "JCOH"]
        if form_type_cd.startswith("COHSS"):
            return ["COH"]
        if form_type_cd.startswith("DAILYCCOH"):
            return ["COH"]
        if form_type_cd.startswith("CORDAILYCC"):
            return ["COH"]
        if form_type_cd.startswith("CORPAC"):
            return ["MPAC", "SPAC", "GPAC"]
        if form_type_cd.startswith("SPACSS"):
            return ["SPAC", "JSPAC"]
        if form_type_cd.startswith("DAILYCPA"):
            return ["SPAC"]
        if form_type_cd.startswith("CORLEG"):
            return ["LEG"]
        return []

    def _base_qs(self, base_form: str):
        if base_form == "COH":
            return (
                Contribution.objects.filter(form_type_cd__startswith="COH")
                .exclude(form_type_cd__startswith="COHSS")
                .exclude(form_type_cd__startswith="CORCOH")
            )
        if base_form == "JCOH":
            return (
                Contribution.objects.filter(form_type_cd__startswith="JCOH")
                .exclude(form_type_cd__startswith="JCOHSS")
            )
        if base_form == "COHSS":
            return (
                Contribution.objects.filter(form_type_cd__startswith="COHSS")
                .exclude(form_type_cd__startswith="CORCOH")
            )
        if base_form == "MPAC":
            return (
                Contribution.objects.filter(form_type_cd__startswith="MPAC")
                .exclude(form_type_cd__startswith="MPACSS")
                .exclude(form_type_cd__startswith="CORPAC")
            )
        if base_form == "SPAC":
            return (
                Contribution.objects.filter(form_type_cd__startswith="SPAC")
                .exclude(form_type_cd__startswith="SPACSS")
                .exclude(form_type_cd__startswith="DAILYCPA")
            )
        if base_form == "GPAC":
            return (
                Contribution.objects.filter(form_type_cd__startswith="GPAC")
                .exclude(form_type_cd__startswith="GPACSS")
            )
        if base_form == "JSPAC":
            return (
                Contribution.objects.filter(form_type_cd__startswith="JSPAC")
                .exclude(form_type_cd__startswith="JSPACSS")
            )
        if base_form == "LEG":
            return (
                Contribution.objects.filter(form_type_cd__startswith="LEG")
                .exclude(form_type_cd__startswith="LEGSS")
            )
        return Contribution.objects.none()

    def _maybe_log(
        self,
        processed,
        total,
        marked_for_delete,
        actually_deleted,
        last_log,
    ):
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                f"[STATUS] processed={processed}/{total}, "
                f"marked_for_delete={marked_for_delete}, "
                f"deleted={actually_deleted}"
            )
            return now
        return last_log
