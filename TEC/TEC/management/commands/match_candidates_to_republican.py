# Filename: <your_app>/management/commands/match_candidates_to_filers.py
import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from django.core.management.base import BaseCommand, CommandError

from ...models import Filer

PARENS_RE = re.compile(r"\([^)]*\)")
NON_ALNUM_RE = re.compile(r"[^A-Z0-9 ]+")
WS_RE = re.compile(r"\s+")

SUFFIXES: Set[str] = {
    "JR",
    "SR",
    "II",
    "III",
    "IV",
    "V",
    "2ND",
    "3RD",
    "4TH",
}

DROP_TOKENS: Set[str] = {
    "THE",
    "HONORABLE",
    "HON",
    "MR",
    "MRS",
    "MS",
    "DR",
    "REV",
    "JUDGE",
    "JUSTICE",
    "SENATOR",
    "REP",
    "REPRESENTATIVE",
    "GOV",
    "GOVERNOR",
    "LT",
    "LIEUTENANT",
    "GEN",
    "GENERAL",
    "COL",
    "COLONEL",
    "CAPT",
    "CAPTAIN",
    "MAJ",
    "MAJOR",
    "SGT",
    "SERGEANT",
}


def normalize_name(s: str) -> str:
    if not s:
        return ""
    s = PARENS_RE.sub(" ", s)
    s = s.replace("&", " ").replace("/", " ")
    s = s.upper()
    s = NON_ALNUM_RE.sub(" ", s)
    s = WS_RE.sub(" ", s).strip()
    if not s:
        return ""
    toks = [t for t in s.split(" ") if t and t not in DROP_TOKENS]
    return " ".join(toks).strip()


def split_candidate_name(candidate_name: str) -> Tuple[str, str, str]:
    n = normalize_name(candidate_name)
    if not n:
        return ("", "", "")
    toks = n.split(" ")
    suffix = ""
    if toks and toks[-1] in SUFFIXES:
        suffix = toks.pop(-1)
    if not toks:
        return ("", "", suffix)
    last = toks.pop(-1)
    first = toks[0] if toks else ""
    return (first, last, suffix)


def candidate_keys(candidate_name: str) -> List[str]:
    n = normalize_name(candidate_name)
    if not n:
        return []
    first, last, suffix = split_candidate_name(candidate_name)
    keys: List[str] = []
    if last and first:
        keys.append(normalize_name(f"{last} {first} {suffix}".strip()))
        keys.append(normalize_name(f"{last} {first}"))
        keys.append(normalize_name(f"{first} {last} {suffix}".strip()))
        keys.append(normalize_name(f"{first} {last}"))
    keys.append(n)
    seen: Set[str] = set()
    out: List[str] = []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


@dataclass(frozen=True)
class FilerView:
    filer_ident: str
    filer_name: str
    filer_name_short: str
    last: str
    first: str
    suffix: str
    republican: bool


def filer_keys(f: FilerView) -> Iterable[str]:
    last = normalize_name(f.last)
    first = normalize_name(f.first)
    suffix = normalize_name(f.suffix)

    if last and first:
        yield normalize_name(f"{last} {first} {suffix}".strip())
        yield normalize_name(f"{last} {first}")
        yield normalize_name(f"{first} {last} {suffix}".strip())
        yield normalize_name(f"{first} {last}")

    if f.filer_name:
        yield normalize_name(f.filer_name)
    if f.filer_name_short:
        yield normalize_name(f.filer_name_short)


class Command(BaseCommand):
    help = "Match CSV candidate_name to Filer records and print per-row match results."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str)
        parser.add_argument(
            "--unique",
            action="store_true",
            default=False,
            help="Print only the first occurrence of each candidate_name.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Do not write updates; print what would happen.",
        )

    def handle(self, *args, **options):
        csv_path = Path(options["csv_path"])
        if not csv_path.exists():
            raise CommandError(f"CSV not found: {csv_path}")

        key_to_filer: Dict[str, FilerView] = {}
        ident_republican: Dict[str, bool] = {}

        qs = Filer.objects.all().values(
            "filer_ident",
            "filer_name",
            "filer_name_short",
            "filer_name_last",
            "filer_name_first",
            "filer_name_suffix_cd",
            "republican",
        )
        for row in qs.iterator(chunk_size=20000):
            fv = FilerView(
                filer_ident=row["filer_ident"],
                filer_name=row.get("filer_name") or "",
                filer_name_short=row.get("filer_name_short") or "",
                last=row.get("filer_name_last") or "",
                first=row.get("filer_name_first") or "",
                suffix=row.get("filer_name_suffix_cd") or "",
                republican=bool(row.get("republican")),
            )
            ident_republican[fv.filer_ident] = fv.republican
            for k in filer_keys(fv):
                if k and k not in key_to_filer:
                    key_to_filer[k] = fv

        seen_candidates: Set[str] = set()
        to_update: Set[str] = set()
        dry_run = bool(options["dry_run"])

        with csv_path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "candidate_name" not in reader.fieldnames:
                raise CommandError("CSV missing required column: candidate_name")

            for i, row in enumerate(reader, start=2):
                raw_candidate = (row.get("candidate_name") or "").strip()
                office = (row.get("office_name") or "").strip()

                if not raw_candidate:
                    self.stdout.write(f"NOMATCH\t<EMPTY>\t{office}\t(line {i})")
                    continue

                if options["unique"]:
                    cn = normalize_name(raw_candidate)
                    if cn in seen_candidates:
                        continue
                    seen_candidates.add(cn)

                match: Optional[FilerView] = None
                for k in candidate_keys(raw_candidate):
                    match = key_to_filer.get(k)
                    if match:
                        break

                if not match:
                    self.stdout.write(f"NOMATCH\t{raw_candidate}\t{office}")
                    continue

                already = ident_republican.get(match.filer_ident, False)
                if already:
                    action = "ALREADY_REP"
                else:
                    if dry_run:
                        action = "WOULD_SET_REP"
                    else:
                        action = "SET_REP"
                        to_update.add(match.filer_ident)
                        ident_republican[match.filer_ident] = True

                self.stdout.write(
                    "MATCH\t"
                    f"{raw_candidate}\t{office}\t"
                    f"{match.filer_ident}\t"
                    f"{match.last}, {match.first} {match.suffix}".strip()
                    + "\t"
                    f"{match.filer_name or match.filer_name_short}"
                    + "\t"
                    f"{action}"
                )

        if (not dry_run) and to_update:
            Filer.objects.filter(filer_ident__in=to_update).update(republican=True)
