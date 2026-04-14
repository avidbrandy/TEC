import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from decimal import Decimal
from typing import List, Optional, Sequence, Set, Tuple

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from TEC.models import Contributor, Contribution, Filer


_STOPWORDS: Set[str] = {
    "THE",
    "A",
    "AN",
    "OF",
    "FOR",
    "TO",
    "IN",
    "ON",
    "AND",
    "AT",
    "BY",
    "FROM",
    "WITH",
    "INC",
    "LTD",
    "LLC",
    "CO",
    "COMPANY",
    "CORP",
    "CORPORATION",
    "ASSOCIATION",
    "ASSN",
    "FOUNDATION",
}

_PAC_HINT_WORDS: Set[str] = {
    "PAC",
    "P.A.C",
    "POLITICAL",
    "ACTION",
    "COMMITTEE",
    "COMMITTE",
    "POL",
}

_NON_WORD_RE = re.compile(r"[^A-Z0-9]+")
_TOKEN_RE = re.compile(r"[A-Z0-9]{2,}")


def _norm(s: str) -> str:
    s = (s or "").upper()
    s = s.replace("&", " AND ")
    s = _NON_WORD_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _tokens(s: str) -> List[str]:
    s = _norm(s)
    toks = [t for t in _TOKEN_RE.findall(s) if t not in _STOPWORDS]
    return toks


def _is_likely_individual(name: str) -> bool:
    # Common TEC canonical individual format: "LAST, FIRST ..."
    n = (name or "").strip()
    if "," not in n:
        return False
    up = _norm(n)
    if any(h in up.split() for h in _PAC_HINT_WORDS):
        return False
    # If it looks like LAST, FIRST (no org keywords), treat as individual.
    # Very permissive: comma + two name-like parts.
    parts = [p.strip() for p in n.split(",") if p.strip()]
    return len(parts) >= 2


def _seq_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _common_token_count(a_toks: Sequence[str], b_toks: Sequence[str]) -> int:
    return len(set(a_toks) & set(b_toks))


def _distinctive_tokens(toks: Sequence[str], k: int = 3) -> List[str]:
    # Prefer long tokens, then earlier tokens.
    uniq = []
    seen = set()
    for t in sorted(toks, key=lambda x: (-len(x), x)):
        if t in seen:
            continue
        seen.add(t)
        uniq.append(t)
        if len(uniq) >= k:
            break
    return uniq


@dataclass(frozen=True)
class Match:
    contributor_id: int
    contributor_name: str
    score: float


def _score_match(pac_name: str, cand_name: str, cand_short: str, pac_toks: Sequence[str], cand_toks: Sequence[str], pac_hint: bool) -> float:
    if not cand_name:
        return 0.0

    ratio = _seq_ratio(pac_name, cand_name)
    ct = _common_token_count(pac_toks, cand_toks)

    score = ratio

    if ct >= 2:
        score += 0.10
    elif ct == 1:
        score += 0.04

    # Short name sometimes closer.
    if cand_short:
        score = max(score, _seq_ratio(pac_name, cand_short) + (0.06 if ct >= 1 else 0.0))

    # PAC metadata hints.
    if pac_hint:
        score += 0.08

    # If candidate explicitly contains PAC-like hints.
    up = _norm(cand_name)
    if any(h in up.split() for h in _PAC_HINT_WORDS):
        score += 0.06

    return min(score, 1.25)


class Command(BaseCommand):
    help = "Link Contributor rows that represent a PAC to the PAC's Filer via Contributor.linked_filer."

    def add_arguments(self, parser):
        parser.add_argument(
            "--filer-id",
            dest="filer_id",
            required=True,
            help="PAC Filer.filer_ident to process (required).",
        )
        parser.add_argument(
            "--contributor-id",
            dest="contributor_ids",
            action="append",
            type=int,
            help="Repeatable. If provided, ONLY links these Contributor.id values to --filer-id and exits (no other work).",
        )
        parser.add_argument(
            "--contributor-ids",
            dest="contributor_ids_csv",
            help="Comma-separated Contributor.id list. Same behavior as repeating --contributor-id.",
        )
        parser.add_argument(
            "--min-amount",
            dest="min_amount",
            type=float,
            default=100.0,
            help="Ignore contributions below this amount (default: 100).",
        )
        parser.add_argument(
            "--record-types",
            dest="record_types",
            default="RCPT",
            help="Comma-separated record_type values to scan (default: RCPT).",
        )
        parser.add_argument(
            "--threshold",
            dest="threshold",
            type=float,
            default=0.99,
            help="Similarity threshold for linking (default: 0.99).",
        )
        parser.add_argument(
            "--dry-run",
            dest="dry_run",
            action="store_true",
            default=False,
            help="Show what would be linked without updating the database.",
        )
        parser.add_argument(
            "--force",
            dest="force",
            action="store_true",
            default=False,
            help="Allow relinking contributors that already have linked_filer set.",
        )
        parser.add_argument(
            "--max-per-filer",
            dest="max_per_filer",
            type=int,
            default=250,
            help="Cap links created per filer (default: 250).",
        )

    def handle(self, *args, **options):
        filer_id = options.get("filer_id")
        min_amount = Decimal(str(options.get("min_amount")))
        threshold = options.get("threshold")
        dry_run = options.get("dry_run")
        force = options.get("force")
        max_per_filer = options.get("max_per_filer")
        record_types = [rt.strip() for rt in (options.get("record_types") or "RCPT").split(",") if rt.strip()]
        contributor_ids = list(options.get("contributor_ids") or [])
        contributor_ids_csv = options.get("contributor_ids_csv") or ""
        if contributor_ids_csv:
            for part in contributor_ids_csv.split(","):
                part = part.strip()
                if part:
                    contributor_ids.append(int(part))
        contributor_ids = sorted(set(contributor_ids))

        if not filer_id:
            raise CommandError("--filer-id is required")

        if contributor_ids:
            pac = Filer.objects.filter(filer_ident=filer_id).first()
            if not pac:
                raise CommandError(f"Filer not found for filer_ident={filer_id}")

            pac_name = pac.filer_name or pac.filer_name_short or ""
            for cid in contributor_ids:
                contributor = Contributor.objects.filter(id=cid).first()
                if not contributor:
                    self.stdout.write(f"{pac.filer_ident} | {pac_name} -> Contributor {cid} not found; skipping")
                    continue

                current_link = getattr(contributor, "linked_filer_id", None)
                if current_link == pac.pk:
                    self.stdout.write(
                        f"{pac.filer_ident} | {pac_name} -> Contributor {contributor.id} already linked"
                    )
                    continue

                if current_link and not force:
                    self.stdout.write(
                        f"{pac.filer_ident} | {pac_name} -> Contributor {contributor.id} already linked to filer_ident={current_link}; use --force to relink"
                    )
                    continue

                if dry_run:
                    self.stdout.write(
                        f"{pac.filer_ident} | {pac_name} -> would link Contributor {contributor.id} | {contributor.canonical_name}"
                    )
                    continue

                contributor.linked_filer = pac
                contributor.save(update_fields=["linked_filer"])
                self.stdout.write(
                    f"{pac.filer_ident} | {pac_name} -> linked Contributor {contributor.id} | {contributor.canonical_name}"
                )

            return


        pac_qs = Filer.objects.filter(filer_ident=filer_id)

        if not pac_qs.exists():
            raise CommandError(f"Filer not found for filer_ident={filer_id}")

        total_linked = 0
        for pac in pac_qs.iterator():
            pac_name = pac.filer_name or pac.filer_name_short or ""
            if not pac_name:
                continue

            pac_toks = _tokens(pac_name)
            if not pac_toks:
                continue

            sig_toks = _distinctive_tokens(pac_toks, k=3)

            # Pre-filter via contributions (receipts on candidate reports) where contributor looks like this PAC.
            # Ignore small-dollar contributions.
            contrib_q = Contribution.objects.filter(
                record_type__in=record_types,
                contribution_amount__gte=min_amount,
            )

            if not force:
                contrib_q = contrib_q.filter(contributor__linked_filer__isnull=True)

            # Token prefilter.
            tok_q = Q()
            for t in sig_toks:
                tok_q |= Q(contributor__canonical_name__icontains=t)
                tok_q |= Q(contributor__contributor_name_short__icontains=t)

            # Extra prefilter: include PAC hints even when name tokens don't match well.
            hint_q = (~Q(contributor__contributor_pac_fein="")) | Q(contributor__contributor_oos_pac_flag="Y")

            contrib_q = contrib_q.filter(tok_q | hint_q)

            cand_ids = list(
                contrib_q.values_list("contributor_id", flat=True).distinct()[: max_per_filer * 20]
            )
            if not cand_ids:
                continue

            cand_qs = Contributor.objects.filter(id__in=cand_ids)
            if not force:
                cand_qs = cand_qs.filter(linked_filer__isnull=True)

            matches: List[Match] = []
            for c in cand_qs.only(
                "id",
                "canonical_name",
                "contributor_name_short",
                "contributor_pac_fein",
                "contributor_oos_pac_flag",
                "linked_filer_id",
            ):
                if not force and getattr(c, "linked_filer_id", None):
                    continue

                cand_name = c.canonical_name or ""
                if _is_likely_individual(cand_name):
                    continue

                cand_toks = _tokens(cand_name)
                if not cand_toks:
                    continue

                pac_hint = bool(getattr(c, "contributor_pac_fein", "") or getattr(c, "contributor_oos_pac_flag", "") == "Y")

                score = _score_match(
                    pac_name=pac_name,
                    cand_name=cand_name,
                    cand_short=getattr(c, "contributor_name_short", "") or "",
                    pac_toks=pac_toks,
                    cand_toks=cand_toks,
                    pac_hint=pac_hint,
                )

                # Primary acceptance criteria (strict): only accept matches at/above the threshold.
                # This prevents token-overlap "near misses" (e.g., "MEDCO HEALTH PAC" vs "BORDER HEALTH PAC").
                if score >= threshold:
                    matches.append(Match(contributor_id=c.id, contributor_name=cand_name, score=score))

            if not matches:
                continue

            matches.sort(key=lambda m: (-m.score, m.contributor_name))
            matches = matches[:max_per_filer]

            match_ids = [m.contributor_id for m in matches]

            if dry_run:
                self.stdout.write(f"{pac.filer_ident} | {pac_name} -> would link {len(match_ids)} contributors")
                for m in matches[:25]:
                    self.stdout.write(f"  {m.contributor_id} | {m.contributor_name} | score={m.score:.3f}")
                if len(matches) > 25:
                    self.stdout.write(f"  ... ({len(matches) - 25} more)")
                continue

            with transaction.atomic():
                # Protect against accidental mass reassignment.
                if force:
                    Contributor.objects.filter(id__in=match_ids).update(linked_filer=pac)
                else:
                    Contributor.objects.filter(id__in=match_ids, linked_filer__isnull=True).update(linked_filer=pac)

            total_linked += len(match_ids)
            self.stdout.write(f"{pac.filer_ident} | {pac_name} -> linked {len(match_ids)} contributors")

        self.stdout.write(f"Total linked: {total_linked}")
