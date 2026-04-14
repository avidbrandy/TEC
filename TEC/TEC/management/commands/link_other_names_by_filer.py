# Filename: TEC/management/commands/link_other_names_by_filer.py
from __future__ import annotations

from collections import defaultdict
from typing import DefaultDict, Dict, List, Set

from django.core.management.base import BaseCommand
from django.db import transaction

from TEC.models import Contribution, Contributor, Filer


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument(
            "--filer-ident",
            dest="filer_ident",
            default=None,
            help="Limit to a single Filer.filer_ident.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Compute and report changes but do not write to DB.",
        )
        parser.add_argument(
            "--limit-filers",
            dest="limit_filers",
            type=int,
            default=0,
            help="Limit number of filers processed (0 = no limit).",
        )
        parser.add_argument(
            "--min-group-size",
            dest="min_group_size",
            type=int,
            default=2,
            help="Only link groups of this size or larger (default: 2).",
        )
        parser.add_argument(
            "--every",
            dest="every",
            type=int,
            default=100,
            help="Progress log frequency in filers processed (default: 100).",
        )

    def handle(self, *args, **opts):
        filer_ident = opts["filer_ident"]
        dry_run: bool = bool(opts["dry_run"])
        limit_filers: int = int(opts["limit_filers"])
        min_group_size: int = int(opts["min_group_size"])
        every: int = int(opts["every"])

        if min_group_size < 2:
            raise ValueError("--min-group-size must be >= 2")
        if every < 1:
            raise ValueError("--every must be >= 1")

        filers_qs = Filer.objects.all().order_by("filer_ident")
        if filer_ident:
            filers_qs = filers_qs.filter(filer_ident=filer_ident)

        total_filers = filers_qs.count()
        if limit_filers:
            total_filers = min(total_filers, limit_filers)

        processed = 0
        matched_filers = 0
        matched_groups = 0
        matched_pairs = 0
        m2m_add_ops = 0

        # If you have very large contribution tables, this keeps per-filer work bounded.
        with transaction.atomic():
            for filer in filers_qs.iterator(chunk_size=500):
                if limit_filers and processed >= limit_filers:
                    break

                processed += 1

                contrib_rows = (
                    Contribution.objects.filter(filer_id=filer.filer_ident)
                    .exclude(contributor_id__isnull=True)
                    .select_related("contributor")
                    .values_list("contributor_id", "contributor__canonical_name")
                    .distinct()
                )

                name_to_contrib_ids: DefaultDict[str, List[int]] = defaultdict(list)
                for cid, cname in contrib_rows.iterator(chunk_size=20000):
                    if not cname:
                        continue
                    name_to_contrib_ids[cname].append(cid)

                # Only consider names that appear on multiple contributors for this filer
                groups = [ids for ids in name_to_contrib_ids.values() if len(ids) >= min_group_size]
                if not groups:
                    if processed % every == 0:
                        self.stdout.write(
                            f"progress filers={processed}/{total_filers} matched_filers={matched_filers} "
                            f"groups={matched_groups} pairs={matched_pairs} writes={m2m_add_ops}"
                        )
                    continue

                matched_filers += 1

                # Load contributors once per filer for name groups
                all_ids: Set[int] = set()
                for ids in groups:
                    all_ids.update(ids)

                id_to_obj: Dict[int, Contributor] = {
                    c.id: c for c in Contributor.objects.filter(id__in=all_ids).only("id", "canonical_name")
                }

                for ids in groups:
                    uniq_ids = sorted(set(ids))
                    if len(uniq_ids) < min_group_size:
                        continue

                    matched_groups += 1

                    # Link as a directed clique via add() for each member.
                    # (If your M2M is symmetrical, Django will store the reverse automatically.)
                    for i, cid in enumerate(uniq_ids):
                        a = id_to_obj.get(cid)
                        if a is None:
                            continue
                        others = [id_to_obj.get(x) for x in uniq_ids if x != cid]
                        others = [o for o in others if o is not None]
                        if not others:
                            continue

                        matched_pairs += len(others)

                        if not dry_run:
                            a.other_names.add(*others)
                            m2m_add_ops += 1

                if processed % every == 0:
                    self.stdout.write(
                        f"progress filers={processed}/{total_filers} matched_filers={matched_filers} "
                        f"groups={matched_groups} pairs={matched_pairs} writes={m2m_add_ops}"
                    )

            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(
            "done "
            f"filers={processed}/{total_filers} "
            f"matched_filers={matched_filers} "
            f"groups={matched_groups} "
            f"pairs={matched_pairs} "
            f"writes={m2m_add_ops} "
            f"dry_run={dry_run}"
        )
