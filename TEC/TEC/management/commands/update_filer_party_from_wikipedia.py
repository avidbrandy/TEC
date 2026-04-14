import html
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, Iterable, List, Optional, Tuple

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from TEC.models import Filer, Contribution


USER_AGENT = "TEC-party-bot/1.2 (contact: local)"


def _http_get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def _http_get_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _clean_name(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"\s+", " ", s)
    return s


_PAREN_RE = re.compile(r"\s*\([^)]*\)\s*")
_SUFFIX_RE = re.compile(r"\b(JR|SR|II|III|IV|V)\.?\b", re.IGNORECASE)
_HONORIFIC_RE = re.compile(
    r"\b(the\s+honorable|honorable|judge|justice|rep\.?|representative|sen\.?|senator|gov\.?|governor)\b",
    re.IGNORECASE,
)


def _ascii_fold(s: str) -> str:
    s = s or ""
    s = unicodedata.normalize("NFKD", s)
    return s.encode("ascii", "ignore").decode("ascii")


def _strip_parentheticals(s: str) -> str:
    return _PAREN_RE.sub(" ", s or "")


def _strip_suffixes(s: str) -> str:
    return _SUFFIX_RE.sub(" ", s or "")


def _swap_last_first(s: str) -> str:
    if "," not in (s or ""):
        return s or ""
    parts = [p.strip() for p in (s or "").split(",") if p.strip()]
    if len(parts) < 2:
        return s or ""
    last = parts[0]
    rest = " ".join(parts[1:])
    return f"{rest} {last}".strip()


def _normalize_person_name(s: str) -> str:
    s = _clean_name(s)
    s = _strip_parentheticals(s)
    s = _strip_suffixes(s)
    s = _swap_last_first(s)
    s = _HONORIFIC_RE.sub(" ", s)
    s = _ascii_fold(s)
    s = re.sub(r"[^A-Za-z0-9\s'\-]", " ", s)
    s = _clean_name(s)
    return s


def _last_name_token(s: str) -> str:
    s = _normalize_person_name(s)
    toks = [t for t in s.split() if t]
    return toks[-1].lower() if toks else ""


def _normalize_for_similarity(s: str) -> str:
    s = _normalize_person_name(s).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


# -----------------------------
# Wikipedia / Wikidata
# -----------------------------

def _wikipedia_search(title_query: str, limit: int = 10) -> List[str]:
    q = urllib.parse.quote(title_query)
    url = (
        "https://en.wikipedia.org/w/api.php"
        f"?action=query&list=search&srsearch={q}&format=json&srlimit={int(limit)}"
    )
    data = _http_get_json(url)
    hits = data.get("query", {}).get("search", []) or []
    return [h.get("title") for h in hits if h.get("title")]


def _wikipedia_page_wikidata_id(title: str) -> Optional[str]:
    t = urllib.parse.quote(title)
    url = (
        "https://en.wikipedia.org/w/api.php"
        f"?action=query&prop=pageprops&ppprop=wikibase_item&titles={t}&format=json"
    )
    data = _http_get_json(url)
    pages = data.get("query", {}).get("pages", {}) or {}
    for _, page in pages.items():
        pp = page.get("pageprops") or {}
        qid = pp.get("wikibase_item")
        if qid:
            return qid
    return None


def _wikidata_entities(ids: Iterable[str], props: str) -> dict:
    ids = [i for i in ids if i]
    if not ids:
        return {}
    joined = "|".join(ids)
    url = (
        "https://www.wikidata.org/w/api.php"
        f"?action=wbgetentities&ids={urllib.parse.quote(joined)}&props={urllib.parse.quote(props)}&format=json"
    )
    return _http_get_json(url)


def _wikidata_labels(ids: Iterable[str]) -> Dict[str, str]:
    data = _wikidata_entities(ids, "labels")
    out: Dict[str, str] = {}
    ents = data.get("entities", {}) or {}
    for qid, ent in ents.items():
        lbl = (ent.get("labels") or {}).get("en", {}).get("value")
        if lbl:
            out[qid] = lbl
    return out


def _wikidata_claim_entity_ids(entity: dict, prop: str) -> List[str]:
    claims = (entity.get("claims") or {}).get(prop) or []
    out: List[str] = []
    for c in claims:
        mainsnak = c.get("mainsnak") or {}
        dv = mainsnak.get("datavalue") or {}
        val = dv.get("value") or {}
        qid = val.get("id")
        if qid:
            out.append(qid)
    return out


def _infer_party_from_labels(labels: Iterable[str]) -> Optional[str]:
    for lbl in labels:
        u = (lbl or "").strip().lower()
        if "republican" in u:
            return "republican"
        if "democratic" in u or "democrat" in u:
            return "democrat"
    return None


def _pick_best_wikipedia_title(name_query: str) -> Tuple[str, float]:
    base = _normalize_person_name(name_query)
    if not base:
        raise CommandError("Empty name query")

    base_sim = _normalize_for_similarity(base)

    queries = [
        base,
        f"{base} Texas",
        f"{base} Texas representative",
        f"{base} Texas House",
    ]

    best_title = ""
    best_score = 0.0

    for q in queries:
        try:
            titles = _wikipedia_search(q, limit=10)
        except Exception:
            continue
        for t in titles:
            if not t:
                continue
            if "(disambiguation)" in t.lower():
                continue
            t_sim = _normalize_for_similarity(t)
            score = SequenceMatcher(None, base_sim, t_sim).ratio()
            if score > best_score:
                best_title = t
                best_score = score

    if not best_title or best_score < 0.70:
        raise CommandError(f'No good Wikipedia match for "{name_query}"')

    return best_title, best_score


# -----------------------------
# house.texas.gov fallback
# -----------------------------

_MEMBER_ANCHOR_RE = re.compile(
    r'<a[^>]+href="/members/(?P<id>\d{3,6})(?:/biography)?"[^>]*>(?P<txt>.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return _clean_name(s)


def _house_index_members() -> List[Tuple[str, str]]:
    try:
        html_text = _http_get_text("https://house.texas.gov/members")
    except Exception:
        return []

    out: List[Tuple[str, str]] = []
    seen = set()

    for m in _MEMBER_ANCHOR_RE.finditer(html_text):
        mid = m.group("id")
        txt = _strip_tags(m.group("txt"))
        if not mid or not txt:
            continue
        if mid in seen:
            continue
        seen.add(mid)
        out.append((mid, txt))

    return out


def _extract_h1_text(html_text: str) -> str:
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html_text or "", flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return ""
    return _strip_tags(m.group(1))


def _house_party_from_member_id(member_id: str) -> Tuple[Optional[str], str, str]:
    bio_url = f"https://house.texas.gov/members/{member_id}/biography"
    try:
        html_text = _http_get_text(bio_url)
    except Exception:
        return None, "", bio_url

    heading = _extract_h1_text(html_text)

    # text-only
    text = _strip_tags(html_text)

    # Prefer explicit party phrases.
    has_rep_party = bool(re.search(r"\bRepublican\s+Party\b", text, flags=re.IGNORECASE))
    has_dem_party = bool(re.search(r"\bDemocratic\s+Party\b", text, flags=re.IGNORECASE))
    if has_rep_party and not has_dem_party:
        return "republican", heading, bio_url
    if has_dem_party and not has_rep_party:
        return "democrat", heading, bio_url

    has_r = bool(re.search(r"\bRepublican\b", text, flags=re.IGNORECASE))
    has_d = bool(re.search(r"\bDemocrat(ic)?\b", text, flags=re.IGNORECASE))
    if has_r and not has_d:
        return "republican", heading, bio_url
    if has_d and not has_r:
        return "democrat", heading, bio_url

    return None, heading, bio_url


def _member_name_from_heading(heading: str) -> str:
    # "Rep. Lopez, Janie - District 37" -> "Lopez, Janie"
    h = _clean_name(heading)
    h = re.sub(r"^Rep\.?\s+", "", h, flags=re.IGNORECASE)
    h = re.sub(r"\s*-\s*District\s+\d+.*$", "", h, flags=re.IGNORECASE)
    return _clean_name(h)


@dataclass
class PartyResult:
    party: Optional[str]
    source: str
    wikipedia_title: str = ""
    wikidata_qid: str = ""
    matched_labels: List[str] = field(default_factory=list)
    house_url: str = ""
    house_heading: str = ""
    similarity_score: float = 0.0


def resolve_party_from_house_texas_gov(name_query: str) -> PartyResult:
    name_query = _clean_name(name_query)
    if not name_query:
        raise CommandError("Empty name query")

    members = _house_index_members()
    if not members:
        return PartyResult(party=None, source="house")

    q_norm = _normalize_for_similarity(name_query)
    q_last = _last_name_token(name_query)

    best_mid = ""
    best_member_name = ""
    best_score = 0.0

    for mid, member_name in members:
        if not member_name:
            continue
        m_last = _last_name_token(member_name)
        if q_last and m_last and q_last != m_last:
            continue

        m_norm = _normalize_for_similarity(member_name)
        score = SequenceMatcher(None, q_norm, m_norm).ratio()
        if score > best_score:
            best_score = score
            best_mid = mid
            best_member_name = member_name

    if not best_mid or best_score < 0.72:
        return PartyResult(party=None, source="house", similarity_score=best_score)

    party, heading, bio_url = _house_party_from_member_id(best_mid)
    if not heading:
        heading = best_member_name

    return PartyResult(
        party=party,
        source="house",
        house_heading=heading,
        house_url=bio_url,
        wikipedia_title=best_member_name,
        similarity_score=best_score,
    )


def resolve_party_from_wikipedia(name_query: str) -> PartyResult:
    name_query = _clean_name(name_query)
    if not name_query:
        raise CommandError("Empty name query")

    title, score = _pick_best_wikipedia_title(name_query)

    qid = _wikipedia_page_wikidata_id(title)
    if not qid:
        raise CommandError(f'No Wikidata item found for Wikipedia page "{title}"')

    ent_data = _wikidata_entities([qid], "claims")
    ent = (ent_data.get("entities") or {}).get(qid) or {}

    party_qids = _wikidata_claim_entity_ids(ent, "P102")  # member of political party
    if not party_qids:
        party_qids = _wikidata_claim_entity_ids(ent, "P1416")  # affiliation

    labels_map = _wikidata_labels(party_qids)
    labels = [labels_map[q] for q in party_qids if q in labels_map]
    party = _infer_party_from_labels(labels)

    return PartyResult(
        party=party,
        source="wikipedia",
        wikipedia_title=title,
        wikidata_qid=qid,
        matched_labels=labels,
        similarity_score=score,
    )


def resolve_party(name_query: str) -> PartyResult:
    pr: Optional[PartyResult] = None
    try:
        pr = resolve_party_from_wikipedia(name_query)
    except CommandError:
        pr = None

    if pr and pr.party:
        return pr

    hr = resolve_party_from_house_texas_gov(name_query)
    if hr.party:
        return hr

    return pr or hr


def apply_party_flags(f: Filer, party: str) -> None:
    if party not in ("republican", "democrat"):
        raise CommandError(f"Unsupported party: {party}")
    if not hasattr(f, "republican") or not hasattr(f, "democrat"):
        raise CommandError("Filer model missing republican/democrat boolean fields")
    f.republican = party == "republican"
    f.democrat = party == "democrat"


def _safe_filer_name(f: Filer) -> str:
    return _clean_name(getattr(f, "filer_name", "") or getattr(f, "filer_name_short", "") or "")


class Command(BaseCommand):
    help = "Set Filer party flags (republican/democrat) using Wikipedia/Wikidata; fallback to house.texas.gov."

    def add_arguments(self, parser):
        parser.add_argument(
            "--filer-id",
            required=False,
            type=str,
            dest="filer_id",
            help="Filer.filerIdent (PK). Required unless --reports-dir is provided.",
        )
        parser.add_argument(
            "--reports-dir",
            required=False,
            type=str,
            dest="reports_dir",
            help="Directory containing report files; each filename (or stem) is treated as a filer id. If provided, --filer-id is optional.",
        )
        parser.add_argument(
            "--pac",
            action="store_true",
            default=False,
            help="Update party flags for recipient filers funded by the PAC (via linked_contributors), instead of the PAC filer itself.",
        )
        parser.add_argument(
            "--name",
            type=str,
            default=None,
            help="Override name used for search (default: filer_name or filer_name_short).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Do not write changes; only print what would be updated.",
        )

    def handle(self, *args, **options):
        filer_ident = (options.get("filer_id") or "").strip()
        reports_dir = (options.get("reports_dir") or "").strip()
        pac_mode = bool(options.get("pac"))
        dry_run = bool(options.get("dry_run"))
        name_override = options.get("name")

        party_cache = {}

        def _discover_filer_ids(base_dir: str) -> List[str]:
            from pathlib import Path

            base = Path(base_dir)
            if not base.exists() or not base.is_dir():
                raise CommandError(f"--reports-dir is not a directory: {base_dir}")

            ids: set[str] = set()

            def _pick_id_from_name(s: str) -> Optional[str]:
                s = (s or "").strip()
                if not s:
                    return None
                if s.isdigit():
                    return s
                groups = re.findall(r"\d+", s)
                if not groups:
                    return None
                groups8 = [g for g in groups if len(g) == 8]
                if groups8:
                    return groups8[0]
                groups.sort(key=len, reverse=True)
                if len(groups[0]) < 3:
                    return None
                return groups[0]

            for entry in base.rglob("*"):
                if entry.is_dir():
                    continue
                for token in (entry.name, entry.stem):
                    fid = _pick_id_from_name(token)
                    if fid:
                        ids.add(fid)
                        break

            return sorted(ids, key=lambda x: int(x))

        def _run_one(fid: str) -> None:
            fid = (fid or "").strip()
            if not fid:
                return

            try:
                filer = Filer.objects.get(pk=fid)
            except Filer.DoesNotExist:
                self.stderr.write(f"Filer not found: {fid}")
                return

            if not hasattr(Filer, "republican") or not hasattr(Filer, "democrat"):
                raise CommandError("Filer model missing republican/democrat fields (run migrations)")

            if not pac_mode:
                if getattr(filer, "republican", False) or getattr(filer, "democrat", False):
                    self.stdout.write(f"{fid} | {_safe_filer_name(filer)} -> already labeled; skipping")
                    return

                name_query = _clean_name(name_override) if name_override else _safe_filer_name(filer)
                if not name_query:
                    raise CommandError(f"Filer has no name fields set: {fid}")

                pr = resolve_party(name_query)
                if not pr.party:
                    if pr.source == "house":
                        raise CommandError(
                            f'Could not infer party for "{name_query}" (Texas House: "{pr.house_heading}", url={pr.house_url})'
                        )
                    raise CommandError(
                        f'Could not infer party for "{name_query}" (Wikipedia: "{pr.wikipedia_title}", Wikidata: {pr.wikidata_qid}, labels={pr.matched_labels})'
                    )

                if dry_run:
                    if pr.source == "house":
                        self.stdout.write(f"{filer.filer_ident} | {_safe_filer_name(filer)} -> {pr.party.upper()} (Texas House: {pr.house_url})")
                    else:
                        self.stdout.write(f"{filer.filer_ident} | {_safe_filer_name(filer)} -> {pr.party.upper()} (Wikipedia: {pr.wikipedia_title})")
                    return

                with transaction.atomic():
                    apply_party_flags(filer, pr.party)
                    filer.save(update_fields=["republican", "democrat"])

                if pr.source == "house":
                    self.stdout.write(f"{filer.filer_ident} | {_safe_filer_name(filer)} -> {pr.party.upper()} (Texas House: {pr.house_url})")
                else:
                    self.stdout.write(f"{filer.filer_ident} | {_safe_filer_name(filer)} -> {pr.party.upper()} (Wikipedia: {pr.wikipedia_title})")
                return

            linked_mgr = getattr(filer, "linked_contributors", None)
            linked_ids = list(linked_mgr.values_list("id", flat=True)) if linked_mgr is not None else []
            if not linked_ids:
                raise CommandError(f"{fid} has no linked_contributors; run link_pac_contributors first")

            recipient_ids = list(
                Contribution.objects.filter(
                    contributor_id__in=linked_ids,
                    record_type="RCPT",
                    contribution_amount__isnull=False,
                )
                .exclude(filer_id=fid)
                .exclude(filer_id__isnull=True)
                .values_list("filer_id", flat=True)
                .distinct()
            )

            if not recipient_ids:
                self.stdout.write(f"{fid} | {_safe_filer_name(filer)} -> no recipient filers found")
                return

            recipients = {f.pk: f for f in Filer.objects.filter(pk__in=recipient_ids)}

            updated = 0
            skipped = 0
            missing = 0

            for rid in recipient_ids:
                rf = recipients.get(rid)
                if not rf:
                    missing += 1
                    continue

                if getattr(rf, "republican", False) or getattr(rf, "democrat", False):
                    skipped += 1
                    continue

                name_query = _clean_name(name_override) if name_override else _safe_filer_name(rf)
                if not name_query:
                    skipped += 1
                    continue

                try:
                    pr = party_cache.get(name_query)
                    if pr is None:
                        pr = resolve_party(name_query)
                        party_cache[name_query] = pr
                except Exception as e:
                    self.stderr.write(f"{rid} | {name_query} -> ERROR: {e}")
                    skipped += 1
                    continue

                if not pr.party:
                    if pr.source == "house":
                        self.stderr.write(f"{rid} | {name_query} -> UNKNOWN (Texas House: {pr.house_url})")
                    else:
                        self.stderr.write(
                            f'{rid} | {name_query} -> UNKNOWN (Wikipedia: "{pr.wikipedia_title}", Wikidata: {pr.wikidata_qid}, labels={pr.matched_labels})'
                        )
                    skipped += 1
                    continue

                if dry_run:
                    if pr.source == "house":
                        self.stdout.write(f"{rid} | {_safe_filer_name(rf)} -> {pr.party.upper()} (Texas House: {pr.house_url})")
                    else:
                        self.stdout.write(f"{rid} | {_safe_filer_name(rf)} -> {pr.party.upper()} (Wikipedia: {pr.wikipedia_title})")
                    updated += 1
                    continue

                with transaction.atomic():
                    apply_party_flags(rf, pr.party)
                    rf.save(update_fields=["republican", "democrat"])

                if pr.source == "house":
                    self.stdout.write(f"{rid} | {_safe_filer_name(rf)} -> {pr.party.upper()} (Texas House: {pr.house_url})")
                else:
                    self.stdout.write(f"{rid} | {_safe_filer_name(rf)} -> {pr.party.upper()} (Wikipedia: {pr.wikipedia_title})")
                updated += 1

            self.stdout.write(
                f"Done. recipients={len(recipient_ids)} updated={updated} skipped={skipped} missing={missing} dry_run={dry_run}"
            )

        if reports_dir:
            ids = _discover_filer_ids(reports_dir)
            if not ids:
                raise CommandError(f"No filer IDs found in --reports-dir: {reports_dir}")
            for fid in ids:
                try:
                    _run_one(fid)
                except CommandError as e:
                    self.stderr.write(str(e))
                    continue
            return

        if not filer_ident:
            raise CommandError("Provide --filer-id or --reports-dir")

        _run_one(filer_ident)
def _name_variants_for_house(name_query: str) -> List[str]:
    name_query = _clean_name(name_query)
    if not name_query:
        return []

    out: List[str] = []

    def _add(s: str) -> None:
        s = _clean_name(s)
        if s and s not in out:
            out.append(s)

    _add(name_query)

    if "," in name_query:
        parts = [p.strip() for p in name_query.split(",") if p.strip()]
        if len(parts) >= 2:
            _add(" ".join(parts[1:] + [parts[0]]))

    toks = name_query.replace(",", " ").split()
    if len(toks) >= 2:
        _add(f"{toks[0]} {toks[-1]}")
    if toks:
        _add(toks[-1])

    return out



