# TEC/management/commands/refresh_reports.py

import os
import re
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from django.core.management.base import BaseCommand
from django.core.management import call_command


LOG_INTERVAL = 15.0


@dataclass(frozen=True)
class EmbeddedFlags:
    filer_ident: str
    top: int
    notes: List[str]
    sources: List[str]


FLAGS_RE = re.compile(r"FLAGS\s+filer_ident\s*=\s*([0-9A-Za-z_-]+)", re.IGNORECASE)


def _extract_pdf_text(pdf_path: str) -> str:
    try:
        from PyPDF2 import PdfReader  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "PyPDF2 is required for refresh_reports. Install: pip install PyPDF2"
        ) from e

    reader = PdfReader(pdf_path)
    parts: List[str] = []
    for page in reader.pages:
        t = page.extract_text() or ""
        if t:
            parts.append(t)
    return "\n".join(parts)


def _parse_flags_from_text(text: str) -> Optional[EmbeddedFlags]:
    if "FLAGS" not in text:
        return None

    idx = text.find("FLAGS")
    if idx < 0:
        return None

    tail = text[idx : idx + 2000]

    m = FLAGS_RE.search(tail)
    if not m:
        return None

    line = ""
    for ln in tail.splitlines():
        if "FLAGS" in ln and "filer_ident" in ln:
            line = ln.strip()
            break
    if not line:
        line = tail.splitlines()[0].strip() if tail.splitlines() else tail.strip()

    if not line.startswith("FLAGS"):
        j = line.find("FLAGS")
        if j >= 0:
            line = line[j:].strip()

    if not line.startswith("FLAGS"):
        return None

    payload = line[len("FLAGS") :].strip()

    kv: Dict[str, str] = {}
    for seg in payload.split(";"):
        seg = seg.strip()
        if not seg:
            continue
        if "=" not in seg:
            continue
        k, v = seg.split("=", 1)
        kv[k.strip().lower()] = v.strip()

    filer_ident = kv.get("filer_ident") or ""
    if not filer_ident:
        return None

    try:
        top = int(kv.get("top") or "10")
    except Exception:
        top = 10

    notes_raw = (kv.get("notes") or "").strip()
    if not notes_raw or notes_raw.upper() == "NONE":
        notes = []
    else:
        notes = [x.strip().upper() for x in notes_raw.split(",") if x.strip()]

    sources_raw = (kv.get("sources") or "").strip()
    if not sources_raw or sources_raw.upper() == "NONE":
        sources = []
    else:
        sources = [x.strip().upper() for x in sources_raw.split(",") if x.strip()]

    return EmbeddedFlags(
        filer_ident=filer_ident.strip(),
        top=top,
        notes=notes,
        sources=sources,
    )


def _normalize_dedupe_preserve(seq: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for v in seq:
        u = (v or "").strip().upper()
        if not u:
            continue
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


class Command(BaseCommand):
    help = (
        "Regenerate existing PDF contribution reports by reading embedded FLAGS from each PDF "
        "and re-running create_contributions_report (or create_pac_report for PDFs under a 'PACs' subfolder) with the same options."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "folder_path",
            nargs="?",
            default=None,
            help='Folder containing PDF reports (optional). Defaults to "reports" ONLY when no override flags are used.',
        )

        parser.add_argument(
            "--pacs-only",
            action="store_true",
            default=False,
            help="Only refresh PDFs under the 'PACs' subfolder (runs create_pac_report).",
        )

        # accept both --notes and --note, same destination
        parser.add_argument(
            "--notes",
            action="append",
            default=[],
            dest="notes",
            help='Override embedded notes. Use "FEC" and/or "INTERIM". Can be provided multiple times.',
        )
        parser.add_argument(
            "--note",
            action="append",
            default=[],
            dest="notes",
            help='Alias for --notes. Override embedded notes. Use "FEC" and/or "INTERIM".',
        )

        # allow multiple sources: --source FEC --source ...
        parser.add_argument(
            "--source",
            action="append",
            default=[],
            help='Override embedded sources. Use "FEC" to add FEC as a source. Can be provided multiple times.',
        )

    def handle(self, *args, **options):
        override_notes = _normalize_dedupe_preserve(options.get("notes") or [])
        override_sources = _normalize_dedupe_preserve(options.get("source") or [])
        has_overrides = bool(override_notes or override_sources)

        pacs_only = bool(options.get("pacs_only"))

        folder_path = (options.get("folder_path") or "").strip()

        if not folder_path:
            if has_overrides:
                self.stderr.write(
                    'folder_path is required when using override flags (--note/--notes/--source).'
                )
                return
            folder_path = "reports"

        if not os.path.isdir(folder_path):
            self.stderr.write(f"Folder not found: {folder_path}")
            return

        folder_abs = os.path.abspath(folder_path)
        pac_root = os.path.abspath(os.path.join(folder_abs, "PACs"))

        walk_root = folder_path
        if pacs_only:
            if os.path.basename(folder_abs).lower() == "pacs":
                pac_root = folder_abs
                walk_root = folder_path
            else:
                walk_root = pac_root

            if not os.path.isdir(walk_root):
                self.stderr.write(f"PACs folder not found: {walk_root}")
                return

        pdf_paths: List[str] = []
        for root, _dirs, files in os.walk(walk_root):
            for name in files:
                if name.lower().endswith(".pdf"):
                    pdf_paths.append(os.path.join(root, name))
        pdf_paths.sort()

        processed = 0
        matched = 0
        regenerated = 0
        skipped = 0
        errors = 0
        last_log = time.time()

        
        skipped_reports: List[str] = []
        error_details: List[str] = []
        for pdf_path in pdf_paths:
            processed += 1

            try:
                text = _extract_pdf_text(pdf_path)
                flags = _parse_flags_from_text(text)
            except Exception as e:
                errors += 1
                msg = f"[ERROR][PARSE] {pdf_path}: {e}"
                self.stderr.write(msg)
                error_details.append(msg)
                last_log = self._maybe_log(
                    processed, len(pdf_paths), matched, regenerated, skipped, errors, last_log
                )
                continue

            if not flags:
                skipped += 1
                skipped_reports.append(pdf_path)
                last_log = self._maybe_log(
                    processed, len(pdf_paths), matched, regenerated, skipped, errors, last_log
                )
                continue

            matched += 1

            notes = override_notes if has_overrides else flags.notes
            sources = override_sources if has_overrides else flags.sources

            # create_contributions_report always includes TEC; only pass extra flags (e.g., FEC) via --source
            sources_cli = [s for s in sources if s and s != "TEC"]

            try:
                cmd_name = "create_pac_report"
                if not pacs_only:
                    pdf_abs = os.path.abspath(pdf_path)
                    is_pac_report = os.path.commonpath([pdf_abs, pac_root]) == pac_root
                    cmd_name = "create_pac_report" if is_pac_report else "create_contributions_report"

                call_command(
                    cmd_name,
                    flags.filer_ident,
                    out=pdf_path,
                    top=flags.top,
                    notes=notes,
                    source=sources_cli,
                )
                regenerated += 1
            except Exception as e:
                errors += 1
                msg = f"[ERROR][REGENERATE] {pdf_path}: {e}"
                self.stderr.write(msg)
                error_details.append(msg)

            last_log = self._maybe_log(
                processed, len(pdf_paths), matched, regenerated, skipped, errors, last_log
            )

        self.stdout.write(
            f"Done. processed={processed}, matched_reports={matched}, regenerated={regenerated}, "
            f"skipped={skipped}, errors={errors}"
        )

        if skipped_reports:
            self.stdout.write("\nSkipped (missing embedded FLAGS):")
            for p in skipped_reports:
                self.stdout.write(f"  [SKIPPED] {p}")

        if error_details:
            self.stdout.write("\nErrors:")
            for msg in error_details:
                self.stdout.write(f"  {msg}")

    def _maybe_log(
        self,
        processed: int,
        total: int,
        matched: int,
        regenerated: int,
        skipped: int,
        errors: int,
        last_log: float,
    ) -> float:
        now = time.time()
        if now - last_log >= LOG_INTERVAL:
            self.stdout.write(
                f"[STATUS] processed={processed}/{total}, matched={matched}, regenerated={regenerated}, "
                f"skipped={skipped}, errors={errors}"
            )
            return now
        return last_log
