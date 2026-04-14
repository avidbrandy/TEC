# TEC/management/commands/import_local_pdf_report.py

import re
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from TEC.models import Filer  # adjust app label if needed


START_FILER_IDENT = "1000000001"
TEN_DIGIT_RE = re.compile(r"^\d{10}$")


def _safe_strip(s: str) -> str:
    return (s or "").strip()


def _split_name(full: str):
    full = _safe_strip(full)
    if not full:
        return ("", "", "")
    parts = full.split()
    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""
    middle = " ".join(parts[1:-1]) if len(parts) > 2 else (parts[1] if len(parts) == 2 else "")
    return (first, middle, last)


def _parse_mmddyyyyish(s: str) -> str:
    s = _safe_strip(s)
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})", s)
    if not m:
        return ""
    mm = int(m.group(1))
    dd = int(m.group(2))
    yyyy = int(m.group(3))
    return f"{yyyy:04d}{mm:02d}{dd:02d}"  # TEC-ish yyyymmdd string


def _parse_period_covered_yymmdd(p1_text: str):
    # expects "12 / 08 /2025 ... THROUGH 12 / 31 /2025"
    m = re.search(
        r"10 PERIOD\s+.*?\n.*?(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4}).*?THROUGH\s+(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})",
        p1_text,
        re.S,
    )
    if not m:
        return ("", "")
    sm, sd, sy, em, ed, ey = map(int, m.groups())
    return (f"{sy:04d}{sm:02d}{sd:02d}", f"{ey:04d}{em:02d}{ed:02d}")


def _extract_cover_fields(pdf_path: Path) -> dict:
    try:
        import pdfplumber  # type: ignore
    except Exception as e:
        raise CommandError(f"pdfplumber not available: {e}")

    with pdfplumber.open(str(pdf_path)) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]

    if not pages:
        raise CommandError("No pages extracted from PDF")

    p1 = pages[0]
    p2 = pages[1] if len(pages) > 1 else ""

    # Candidate name (page 2 is the cleanest in this PDF)
    m = re.search(r"15\s+C/OH NAME\s+(.+)", p2)
    candidate_name = _safe_strip(m.group(1)) if m else ""

    # Candidate mailing address line (page 1)
    m = re.search(r"OFFICEHOLDER\s+([0-9].+?)\n", p1)
    cand_addr_line = _safe_strip(m.group(1)) if m else ""
    # example: "319 S. Flores San Antonio TX 78204"
    addr_m = re.search(r"^(.*)\s+([A-Za-z .'-]+)\s+([A-Z]{2})\s+(\d{5})(?:-\d{4})?$", cand_addr_line)
    cand_street = _safe_strip(addr_m.group(1)) if addr_m else cand_addr_line
    cand_city = _safe_strip(addr_m.group(2)) if addr_m else ""
    cand_state = _safe_strip(addr_m.group(3)) if addr_m else ""
    cand_zip = _safe_strip(addr_m.group(4)) if addr_m else ""

    # Candidate phone (page 1)
    m = re.search(r"OFFICEHOLDER\s+PHONE\s+\(\s*(\d{3})\s*\)\s*([0-9-]{7,})", p1)
    cand_phone = ""
    if m:
        cand_phone = f"{m.group(1)}-{m.group(2).replace(' ', '')}"

    # Treasurer first/last (page 1)
    m = re.search(r"TREASURER\s+Mr\s+([A-Za-z]+).*?\n.*?\n.*?\n.*?\n([A-Za-z]+)\n7\s+CAMPAIGN", p1, re.S)
    treas_first = _safe_strip(m.group(1)) if m else ""
    treas_last = _safe_strip(m.group(2)) if m else ""

    # Treasurer address / city-state-zip (page 1)
    m = re.search(r"TREASURER\s+([0-9].+?)\nADDRESS", p1)
    treas_street = _safe_strip(m.group(1)) if m else ""
    # city/state/zip appears above as "San Antonio TX 78204" on this PDF; reuse candidate city/state/zip if not found
    m2 = re.search(r"7\s+CAMPAIGN STREET ADDRESS.*?\n([A-Za-z .'-]+)\s+([A-Z]{2})\s+(\d{5})", p1, re.S)
    treas_city = _safe_strip(m2.group(1)) if m2 else cand_city
    treas_state = _safe_strip(m2.group(2)) if m2 else cand_state
    treas_zip = _safe_strip(m2.group(3)) if m2 else cand_zip

    # Treasurer phone
    m = re.search(r"TREASURER\s+PHONE\s+\(\s*(\d{3})\s*\)\s*([0-9-]{7,})", p1)
    treas_phone = ""
    if m:
        treas_phone = f"{m.group(1)}-{m.group(2).replace(' ', '')}"

    # Office sought (page 1)
    m = re.search(r"13\s+OFF!CE SOUGHT.*?\n(.+?)\n", p1, re.S)
    office_sought = _safe_strip(m.group(1)) if m else ""

    # Report type (page 1)
    report_type = ""
    if "9 REPORT TYPE [x] January 15" in p1:
        report_type = "JAN15"

    # Period covered (yyyymmdd strings)
    covered_start, covered_end = _parse_period_covered_yymmdd(p1)

    # Election date (yyyymmdd string)
    m = re.search(r"11\s+ELECTION.*?\n(\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4})", p1, re.S)
    election_dt = _parse_mmddyyyyish(m.group(1)) if m else ""

    return {
        "candidate_name": candidate_name,
        "cand_street": cand_street,
        "cand_city": cand_city,
        "cand_state": cand_state,
        "cand_zip": cand_zip,
        "cand_phone": cand_phone,
        "treas_first": treas_first,
        "treas_last": treas_last,
        "treas_street": treas_street,
        "treas_city": treas_city,
        "treas_state": treas_state,
        "treas_zip": treas_zip,
        "treas_phone": treas_phone,
        "office_sought": office_sought,
        "report_type": report_type,
        "covered_start": covered_start,
        "covered_end": covered_end,
        "election_dt": election_dt,
    }


def _next_filer_ident() -> str:
    qs = (
        Filer.objects.filter(filer_ident__gte=START_FILER_IDENT, filer_ident__regex=r"^\d{10}$")
        .order_by("-filer_ident")
        .values_list("filer_ident", flat=True)
    )
    last = qs.first()
    if not last:
        return START_FILER_IDENT
    return f"{int(last) + 1:010d}"


class Command(BaseCommand):
    help = "Import a local (non-TEC) C/OH campaign finance PDF into the database as a new Filer."

    def add_arguments(self, parser):
        parser.add_argument("pdf_path", type=str)

    @transaction.atomic
    def handle(self, *args, **options):
        pdf_path = Path(options["pdf_path"]).expanduser().resolve()
        if not pdf_path.exists():
            raise CommandError(f"PDF not found: {pdf_path}")
        if pdf_path.suffix.lower() != ".pdf":
            raise CommandError("Input must be a .pdf file")

        fields = _extract_cover_fields(pdf_path)

        filer_ident = _next_filer_ident()

        first, middle, last = _split_name(fields["candidate_name"])

        filer = Filer(
            filer_ident=filer_ident,
            filer_type_cd="LOCAL",
            filer_name=fields["candidate_name"],
            filer_name_first=first,
            filer_name_last=last,
            filer_name_short=fields["candidate_name"],
            filer_mailing_addr1=fields["cand_street"],
            filer_mailing_city=fields["cand_city"],
            filer_mailing_state_cd=fields["cand_state"],
            filer_mailing_postal_code=fields["cand_zip"],
            filer_primary_phone_number=fields["cand_phone"],
            treas_name_first=fields["treas_first"],
            treas_name_last=fields["treas_last"],
            treas_street_addr1=fields["treas_street"],
            treas_street_city=fields["treas_city"],
            treas_street_state_cd=fields["treas_state"],
            treas_street_postal_code=fields["treas_zip"],
            treas_primary_phone_number=fields["treas_phone"],
            contest_seek_office_descr=fields["office_sought"],
            filer_eff_start_dt=fields["covered_start"],
            filer_eff_stop_dt=fields["covered_end"],
        )
        filer.save()

        self.stdout.write(filer_ident)
