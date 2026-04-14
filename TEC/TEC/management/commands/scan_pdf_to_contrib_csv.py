from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
import pandas as pd
from django.core.management.base import BaseCommand, CommandError


COLUMNS = [
    "recordType",
    "formTypeCd",
    "schedFormTypeCd",
    "reportInfoIdent",
    "receivedDt",
    "infoOnlyFlag",
    "filerIdent",
    "filerTypeCd",
    "filerName",
    "contributionInfoId",
    "contributionDt",
    "contributionAmount",
    "contributionDescr",
    "itemizeFlag",
    "travelFlag",
    "contributorPersentTypeCd",
    "contributorNameOrganization",
    "contributorNameLast",
    "contributorNameSuffixCd",
    "contributorNameFirst",
    "contributorNamePrefixCd",
    "contributorNameShort",
    "contributorStreetCity",
    "contributorStreetStateCd",
    "contributorStreetCountyCd",
    "contributorStreetCountryCd",
    "contributorStreetPostalCode",
    "contributorStreetRegion",
    "contributorEmployer",
    "contributorOccupation",
    "contributorJobTitle",
    "contributorPacFein",
    "contributorOosPacFlag",
    "contributorLawFirmName",
    "contributorSpouseLawFirmName",
    "contributorParent1LawFirmName",
    "contributorParent2LawFirmName",
]

DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4})\b")
AMT_RE = re.compile(r"\b([0-9][0-9,]*\.[0-9]{2})\b")
STATE_ZIP_RE = re.compile(r"\b([A-Z]{2})\s+(\d{5})(?:\b|$)")

MONEY_ROW_RE = re.compile(r"^\$\s*([0-9][0-9,]*\.[0-9]{2})\s+")
ELECTRONIC_DT_RE = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s*(\d{1,2}:\d{2})")

A2_AMT_DESC_RE = re.compile(r"\b([0-9][0-9,]*\.[0-9]{2})\s*(?:\||I)\s*(.+)$")


def normalize_amount(s: str) -> float:
    return float(s.replace(",", ""))


def yyyymmdd(mmddyyyy: str) -> int:
    m, d, y = mmddyyyy.split("/")
    return int(f"{int(y):04d}{int(m):02d}{int(d):02d}")


def clean_ocr(s: str) -> str:
    s = s.replace("•", " ").replace("·", ".")
    # protect decimals
    s = re.sub(r"(?<=\d)\.(?=\d)", "<DEC>", s)

    # heavy dot leaders / letter-dot noise
    if s.count(".") >= 10:
        s = s.replace(".", " ")
    else:
        # remove dot between letters only
        s = re.sub(r"(?<=[A-Za-z])\s*\.\s*(?=[A-Za-z])", "", s)

    # collapse spaced single-letter runs: "D o o r" -> "Door"
    while True:
        s2 = re.sub(r"\b([A-Za-z])\s+(?=[A-Za-z]\b)", r"\1", s)
        if s2 == s:
            break
        s = s2

    s = s.replace("<DEC>", ".")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def looks_like_header(line: str) -> bool:
    u = line.upper().strip()
    return (
        not u
        or "SCHEDULE" in u
        or "INSTRUCTION" in u
        or "TOTAL PAGES" in u
        or "FILER NAME" in u
        or "FILER ID" in u
        or "ETHICS COMMISSION" in u
        or "ATTACH ADDITIONAL COPIES" in u
        or u.startswith("NON-MONETARY")
        or u.startswith("MONETARY")
        or u.startswith("FORMS PROVIDED")
        or u.startswith("REVISED")
        or "CONTRIBUTION $ I DESCRIPTION" in u
        or u.startswith("CONTRIBUTION $")
    )


def split_name(name: str) -> tuple[str, str]:
    name = clean_ocr(name)
    name = " ".join(name.split()).strip(" ,.")
    if not name:
        return "", ""
    parts = name.split()
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def find_nearest_name(lines: list[str], idx: int) -> str:
    for j in range(idx - 1, max(-1, idx - 10), -1):
        s = clean_ocr(lines[j].strip())
        if looks_like_header(s):
            continue
        if DATE_RE.search(s):
            continue
        if MONEY_ROW_RE.match(s):
            continue
        if s.startswith(".") or set(s) <= {".", " "}:
            continue
        if STATE_ZIP_RE.search(s):
            continue
        if AMT_RE.search(s) and len(s) < 18:
            continue
        return s
    return ""


def find_address_line(lines: list[str], start: int, stop: int) -> tuple[str, str, str]:
    for j in range(start, stop):
        s = clean_ocr(lines[j].strip())
        if not s or looks_like_header(s):
            continue
        m = STATE_ZIP_RE.search(s)
        if m:
            state, zip5 = m.group(1), m.group(2)
            street_city = s[: m.start()].strip(" ,")
            return street_city, state, zip5
    return "", "", ""


def find_occ_emp(lines: list[str], start: int, stop: int) -> tuple[str, str]:
    cands = []
    for j in range(start, stop):
        s = clean_ocr(lines[j].strip())
        if not s or looks_like_header(s):
            continue
        if DATE_RE.search(s):
            continue
        if MONEY_ROW_RE.match(s):
            continue
        if STATE_ZIP_RE.search(s):
            continue
        cands.append(s)
        if len(cands) >= 2:
            break
    if not cands:
        return "", ""
    if len(cands) == 1:
        return cands[0], ""
    return cands[0], cands[1]


@dataclass
class ParsedRow:
    sched: str
    contribution_dt: int
    amount: float
    descr: str
    first: str
    last: str
    street_city: str
    state: str
    zip5: str
    occupation: str
    employer: str


def classify_page(text: str) -> str:
    u = (text or "").upper()
    if "AMOUNT PAID AT" in u and "DONOR EMPLOYER" in u:
        return "A1_ELECTRONIC"
    if "SCHEDULE A2" in u and "NON-MONETARY" in u:
        return "A2"
    if "SCHEDULE A1" in u and "MONETARY" in u:
        return "A1"
    return ""


def parse_a1_page(text: str) -> list[ParsedRow]:
    lines = [ln.strip() for ln in (text or "").splitlines()]
    out: list[ParsedRow] = []

    for i, raw in enumerate(lines):
        ln = clean_ocr(raw)
        md = DATE_RE.search(ln)
        if not md:
            continue

        amt = None
        m_amt = AMT_RE.findall(ln)
        if m_amt:
            amt = normalize_amount(m_amt[-1])
        else:
            for k in range(i + 1, min(len(lines), i + 3)):
                mm = AMT_RE.findall(clean_ocr(lines[k]))
                if mm:
                    amt = normalize_amount(mm[-1])
                    break
        if amt is None:
            continue

        dt = yyyymmdd(md.group(1))
        name = find_nearest_name(lines, i)
        first, last = split_name(name)
        street_city, state, zip5 = find_address_line(lines, i + 1, min(len(lines), i + 16))

        stop = min(len(lines), i + 22)
        for k in range(i + 1, stop):
            if DATE_RE.search(clean_ocr(lines[k])):
                stop = k
                break
        occ, emp = find_occ_emp(lines, i + 1, stop)

        out.append(
            ParsedRow(
                sched="A1",
                contribution_dt=dt,
                amount=amt,
                descr="monetary contribution",
                first=first,
                last=last,
                street_city=street_city,
                state=state,
                zip5=zip5,
                occupation=occ,
                employer=emp,
            )
        )
    return out


def parse_a2_page(text: str) -> list[ParsedRow]:
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    out: list[ParsedRow] = []

    for i, raw in enumerate(lines):
        ln = clean_ocr(raw)
        m_ad = A2_AMT_DESC_RE.search(ln)
        if not m_ad:
            continue

        amount = normalize_amount(m_ad.group(1))
        descr = m_ad.group(2).strip()

        if i + 1 < len(lines):
            nxt = clean_ocr(lines[i + 1]).strip()
            if nxt.startswith("I "):
                descr = f"{descr} {nxt[2:].strip()}".strip()

        dt = None
        md = DATE_RE.search(ln)
        if md:
            dt = yyyymmdd(md.group(1))
        else:
            for k in range(max(0, i - 6), min(len(lines), i + 7)):
                md2 = DATE_RE.search(clean_ocr(lines[k]))
                if md2:
                    dt = yyyymmdd(md2.group(1))
                    break
        if dt is None:
            continue

        name = ""
        if md:
            astart = ln.find(m_ad.group(1))
            if astart != -1:
                name = ln[md.end() : astart].strip(" ,.-")
        if not name:
            name = find_nearest_name(lines, i)

        first, last = split_name(name)
        street_city, state, zip5 = find_address_line(lines, i + 1, min(len(lines), i + 18))
        occ, emp = find_occ_emp(lines, i + 1, min(len(lines), i + 26))

        out.append(
            ParsedRow(
                sched="A2",
                contribution_dt=dt,
                amount=amount,
                descr=f"in-kind: {descr}",
                first=first,
                last=last,
                street_city=street_city,
                state=state,
                zip5=zip5,
                occupation=occ,
                employer=emp,
            )
        )

    return out


def parse_electronic_rows(text: str) -> list[ParsedRow]:
    out: list[ParsedRow] = []
    lines = [ln.strip() for ln in (text or "").splitlines()]

    for ln in lines:
        m_money = MONEY_ROW_RE.match(ln)
        if not m_money:
            continue
        amount = normalize_amount(m_money.group(1))

        m_dt = ELECTRONIC_DT_RE.search(ln)
        if not m_dt:
            continue
        contrib_dt = yyyymmdd(m_dt.group(1))

        line2 = ln[m_money.end() :]
        line2 = line2.replace(m_dt.group(0), " ").strip()

        m_sz_all = list(STATE_ZIP_RE.finditer(line2))
        if not m_sz_all:
            continue
        m_sz = m_sz_all[-1]
        state = m_sz.group(1)
        zip5 = m_sz.group(2)

        left = line2[: m_sz.start()].strip()
        right = line2[m_sz.end() :].strip()

        tokens_left = left.split()
        if len(tokens_left) < 3:
            continue

        first = tokens_left[0].strip(" ,:")
        rest = tokens_left[1:]
        last_parts = []
        addr_start = 0
        for j, tok in enumerate(rest):
            if re.match(r"^\d", tok) or tok.upper() in {"PO", "P.O.", "P.O", "BOX", "POBOX", "P.O.BOX"}:
                addr_start = j
                break
            last_parts.append(tok.strip(" ,:"))
        else:
            addr_start = len(rest)
        last = " ".join([p for p in last_parts if p]).strip()
        addr_city = " ".join(rest[addr_start:]).strip()

        occ = right.strip()
        emp = ""
        low = occ.lower()
        if low == "not employed not employed":
            occ, emp = "Not Employed", "Not Employed"
        elif low.endswith(" self employed"):
            occ, emp = occ[: -(len(" self employed"))].strip(), "self employed"
        elif low.endswith(" self"):
            occ, emp = occ[: -(len(" self"))].strip(), "self"

        out.append(
            ParsedRow(
                sched="A1",
                contribution_dt=contrib_dt,
                amount=amount,
                descr="electronic contribution",
                first=first,
                last=last,
                street_city=addr_city,
                state=state,
                zip5=zip5,
                occupation=occ,
                employer=emp,
            )
        )

    return out


def extract_rows(pdf_path: Path) -> list[ParsedRow]:
    rows: list[ParsedRow] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            t = page.extract_text() or ""
            kind = classify_page(t)
            if kind == "A1":
                rows.extend(parse_a1_page(t))
            elif kind == "A2":
                rows.extend(parse_a2_page(t))
            elif kind == "A1_ELECTRONIC":
                rows.extend(parse_electronic_rows(t))
    return rows


def build_output(
    pdf_path: Path,
    out_csv: Path,
    filer_ident: int,
    filer_type_cd: str,
    filer_name: str,
    report_info_ident: int,
    received_dt: int,
    contribution_info_start: int,
) -> int:
    parsed = extract_rows(pdf_path)
    if not parsed:
        raise CommandError("No contributions parsed from PDF.")

    out_rows: list[dict] = []
    next_id = contribution_info_start

    for r in parsed:
        row = {c: "" for c in COLUMNS}

        row["recordType"] = "RCPT"
        row["formTypeCd"] = "COH"
        row["schedFormTypeCd"] = r.sched
        row["reportInfoIdent"] = int(report_info_ident)
        row["receivedDt"] = int(received_dt) if received_dt else ""
        row["infoOnlyFlag"] = "N"
        row["filerIdent"] = int(filer_ident)
        row["filerTypeCd"] = filer_type_cd
        row["filerName"] = filer_name

        row["contributionInfoId"] = int(next_id)
        next_id += 1

        row["contributionDt"] = int(r.contribution_dt)
        row["contributionAmount"] = float(r.amount)
        row["contributionDescr"] = r.descr
        row["itemizeFlag"] = "Y"
        row["travelFlag"] = "N"
        row["contributorPersentTypeCd"] = "IND"
        row["contributorNameOrganization"] = ""
        row["contributorNameLast"] = r.last
        row["contributorNameSuffixCd"] = ""
        row["contributorNameFirst"] = r.first
        row["contributorNamePrefixCd"] = ""
        row["contributorNameShort"] = ""
        row["contributorStreetCity"] = r.street_city
        row["contributorStreetStateCd"] = r.state
        row["contributorStreetCountyCd"] = ""
        row["contributorStreetCountryCd"] = "USA"
        row["contributorStreetPostalCode"] = r.zip5
        row["contributorStreetRegion"] = ""
        row["contributorEmployer"] = r.employer
        row["contributorOccupation"] = r.occupation
        row["contributorJobTitle"] = ""
        row["contributorPacFein"] = ""
        row["contributorOosPacFlag"] = "N"
        row["contributorLawFirmName"] = ""
        row["contributorSpouseLawFirmName"] = ""
        row["contributorParent1LawFirmName"] = ""
        row["contributorParent2LawFirmName"] = ""

        out_rows.append(row)

    df = pd.DataFrame(out_rows, columns=COLUMNS)
    df.to_csv(out_csv, index=False)
    return len(out_rows)


class Command(BaseCommand):
    help = "Scan a TEC COH PDF and output a CSV matching the standard TEC contributions schema."

    def add_arguments(self, parser):
        parser.add_argument("pdf", help="Input PDF path")
        parser.add_argument("--out", help="Output CSV path (default: <pdf>.csv)")
        parser.add_argument("--filer-ident", type=int, default=1000000001)
        parser.add_argument("--filer-type-cd", default="COH")
        parser.add_argument("--filer-name", default="Shannon W. Locke")
        parser.add_argument("--report-info-ident", type=int, default=0)
        parser.add_argument("--received-dt", type=int, default=0, help="YYYYMMDD; 0 leaves blank")
        parser.add_argument("--contribution-info-start", type=int, default=1)

    def handle(self, *args, **opts):
        pdf_path = Path(opts["pdf"]).expanduser().resolve()
        if not pdf_path.exists():
            raise CommandError(f"PDF not found: {pdf_path}")

        out_csv = Path(opts["out"]).expanduser().resolve() if opts.get("out") else pdf_path.with_suffix(".csv")

        n = build_output(
            pdf_path=pdf_path,
            out_csv=out_csv,
            filer_ident=int(opts["filer_ident"]),
            filer_type_cd=str(opts["filer_type_cd"]),
            filer_name=str(opts["filer_name"]),
            report_info_ident=int(opts["report_info_ident"]),
            received_dt=int(opts["received_dt"]),
            contribution_info_start=int(opts["contribution_info_start"]),
        )
        self.stdout.write(f"wrote {n} rows -> {out_csv}")
