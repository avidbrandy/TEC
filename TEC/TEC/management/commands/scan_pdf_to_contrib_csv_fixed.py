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
        or "FULL NAME OF CONTRIBUTOR" in u
        or "CONTRIBUTOR ADDRESS" in u
        or "PRINCIPAL OCCUPATION" in u
        or "JOB TITLE" in u
        or u == "EMPLOYER (SEE INSTRUCTIONS)"
        or u.startswith("EMPLOYER")
        or u.startswith("DATE FULL NAME OF CONTRIBUTOR")

    )


def split_name(name: str) -> tuple[str, str]:
    name = clean_ocr(name)
    name = " ".join(name.split()).strip(" ,.")
    if not name:
        return "", ""

    tokens = name.split()
    # strip common honorifics/prefixes
    if tokens and tokens[0].rstrip(".").lower() in {"mr", "mrs", "ms", "miss", "dr", "judge", "hon"}:
        tokens = tokens[1:]
    if not tokens:
        return "", ""

    # collapse trailing comma-only tokens
    tokens = [t.strip(" ,") for t in tokens if t.strip(" ,")]

    if len(tokens) == 1:
        return tokens[0], ""

    first = tokens[0]
    last = " ".join(tokens[1:]).strip()
    return first, last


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


def _extract_name_after_marker(lines: list[str], marker_pred) -> str:
    for i, ln in enumerate(lines):
        if marker_pred(ln):
            for j in range(i + 1, min(len(lines), i + 8)):
                s = clean_ocr(lines[j])
                if not s or looks_like_header(s):
                    continue
                if any(ch.isdigit() for ch in s):
                    continue
                if len(s.split()) >= 2:
                    return s
    return ""


def normalize_person_name(s: str) -> str:
    s = clean_ocr(s)
    s = re.sub(r"^(Mr|Mrs|Ms|Dr|Hon|Judge)\.?(?=[A-Z])", r"\1. ", s)
    s = re.sub(r"\b(Mr|Mrs|Ms|Dr|Hon|Judge)(?=[A-Z])", r"\1 ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_filer_name(pdf_path: Path) -> str:
    with pdfplumber.open(pdf_path) as pdf:
        pages = pdf.pages
        if not pages:
            return ""
        # primary: cover sheet page 1 (section 3) heuristic; fallback to pages 2-3 where name is repeated cleanly
        texts = []
        for p in pages[:3]:
            texts.append(p.extract_text() or "")

    # page 3 usually contains "FILER NAME" line (cleanest)
    for t in reversed(texts):
        lines = [ln.strip() for ln in t.splitlines()]
        name = _extract_name_after_marker(
            lines,
            lambda x: ("FILER NAME" in (x or "").upper()) or ("C/OH NAME" in (x or "").upper()),
        )
        if name:
            return normalize_person_name(name)

    # fallback: first plausible person-name-like line on page 1
    lines1 = [ln.strip() for ln in (texts[0] if texts else "").splitlines()]
    for ln in lines1:
        s = clean_ocr(ln)
        if not s or looks_like_header(s):
            continue
        if any(ch.isdigit() for ch in s):
            continue
        if len(s.split()) >= 2 and any(c.isalpha() for c in s):
            return normalize_person_name(s)
    return ""


def parse_a1_page(text: str) -> list[ParsedRow]:
    lines = [ln.strip() for ln in (text or "").splitlines()]
    out: list[ParsedRow] = []

    def next_name(start_idx: int) -> tuple[str, int]:
        for j in range(start_idx, min(len(lines), start_idx + 5)):
            s = clean_ocr(lines[j].strip())
            if not s or looks_like_header(s):
                continue
            if DATE_RE.search(s) or AMT_RE.search(s) or MONEY_ROW_RE.match(s):
                continue
            if STATE_ZIP_RE.search(s):
                continue
            if any(ch.isdigit() for ch in s):
                continue
            if len(s.split()) >= 2:
                return s, j
        return "", -1

    def address_with_index(start: int, stop: int) -> tuple[str, str, str, int]:
        for j in range(start, stop):
            s = clean_ocr(lines[j].strip())
            if not s or looks_like_header(s):
                continue
            m = STATE_ZIP_RE.search(s)
            if m:
                state, zip5 = m.group(1), m.group(2)
                street_city = s[: m.start()].strip(" ,")
                return street_city, state, zip5, j
        return "", "", "", -1

    for i, raw in enumerate(lines):
        ln = clean_ocr(raw)
        md = DATE_RE.search(ln)
        if not md:
            continue

        amt_iter = list(AMT_RE.finditer(ln))
        if not amt_iter:
            continue
        amt_match = amt_iter[-1]
        amt = normalize_amount(amt_match.group(1))
        dt = yyyymmdd(md.group(1))

        # name is usually on the next line after the date/amount line
        name, name_idx = next_name(i + 1)

        # fallback: sometimes name is on the same line between date and amount
        if not name:
            astart = amt_match.start()
            cand = ln[md.end() : astart].strip(" ,.-|")
            cand = re.sub(r"\bFULL\s+NAME\s+OF\s+CONTRIBUTOR\b", "", cand, flags=re.I).strip(" ,.-|")
            if cand and len(cand.split()) >= 2:
                name = cand

        if not name:
            name = find_nearest_name(lines, i)

        first, last = split_name(name)

        street_city, state, zip5, addr_idx = address_with_index(i + 1, min(len(lines), i + 18))

        # determine block end by next date occurrence
        stop = min(len(lines), i + 26)
        for k in range(i + 1, stop):
            if DATE_RE.search(clean_ocr(lines[k])):
                stop = k
                break

        occ_start = (addr_idx + 1) if addr_idx != -1 else (name_idx + 1 if name_idx != -1 else i + 1)
        occ, emp = find_occ_emp(lines, occ_start, stop)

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
        parser.add_argument("--filer-name", default="", help="Override filerName; default: auto-detect from PDF cover sheet")
        parser.add_argument("--report-info-ident", type=int, default=0)
        parser.add_argument("--received-dt", type=int, default=0, help="YYYYMMDD; 0 leaves blank")
        parser.add_argument("--contribution-info-start", type=int, default=1)

    def handle(self, *args, **opts):
        pdf_path = Path(opts["pdf"]).expanduser().resolve()
        if not pdf_path.exists():
            raise CommandError(f"PDF not found: {pdf_path}")

        out_csv = Path(opts["out"]).expanduser().resolve() if opts.get("out") else pdf_path.with_suffix(".csv")

        filer_name = str(opts["filer_name"]).strip() or extract_filer_name(pdf_path)

        n = build_output(
            pdf_path=pdf_path,
            out_csv=out_csv,
            filer_ident=int(opts["filer_ident"]),
            filer_type_cd=str(opts["filer_type_cd"]),
            filer_name=filer_name,
            report_info_ident=int(opts["report_info_ident"]),
            received_dt=int(opts["received_dt"]),
            contribution_info_start=int(opts["contribution_info_start"]),
        )
        self.stdout.write(f"wrote {n} rows -> {out_csv}")
