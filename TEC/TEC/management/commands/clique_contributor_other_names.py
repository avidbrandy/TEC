# Filename: <your_app>/management/commands/clique_contributor_other_names.py
from __future__ import annotations

from collections import defaultdict, deque
from itertools import combinations
from typing import Dict, Iterable, List, Set, Tuple

from django.core.management.base import BaseCommand
from django.db import transaction

from ...models import Contributor


def _through_fk_attnames_for_contributor_m2m(through, model) -> Tuple[str, str]:
    fks = [
        f for f in through._meta.fields
        if getattr(f, "many_to_one", False) and getattr(f, "related_model", None) is model
    ]
    if len(fks) != 2:
        raise RuntimeError("Could not introspect M2M through fields for Contributor.other_names")
    return fks[0].attname, fks[1].attname


def _existing_edges(through, a_att: str, b_att: str, ids: List[int]) -> Set[Tuple[int, int]]:
    return set(
        through.objects.filter(**{f"{a_att}__in": ids, f"{b_att}__in": ids}).values_list(a_att, b_att)
    )


def _missing_directed_clique_edges(ids: List[int], existing: Set[Tuple[int, int]]) -> List[Tuple[int, int]]:
    undirected = list(combinations(ids, 2))
    want: List[Tuple[int, int]] = []
    for i, j in undirected:
        want.append((i, j))
        want.append((j, i))
    return [(i, j) for (i, j) in want if (i, j) not in existing]


def _bulk_add_edges(through, a_att: str, b_att: str, edges: Iterable[Tuple[int, int]]):
    rows = [through(**{a_att: i, b_att: j}) for i, j in edges if i != j]
    if rows:
        through.objects.bulk_create(rows, ignore_conflicts=True, batch_size=5000)


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", default=False)
        parser.add_argument("--min-size", type=int, default=2)
        parser.add_argument(
            "--filer-id",
            type=str,
            default=None,
            help="Limit filer-linked clique linking to a single Filer.filer_ident",
        )

    def handle(self, *args, **opts):
        dry_run: bool = opts["dry_run"]
        min_size: int = opts["min_size"]
        filer_id: str | None = opts["filer_id"]

        through = Contributor.other_names.through
        a_att, b_att = _through_fk_attnames_for_contributor_m2m(through, Contributor)

        total_missing_components = 0
        total_missing_filers = 0
        components_count = 0
        filer_groups_count = 0

        with transaction.atomic():
            # Part 1: close existing other_names graph components into full directed cliques
            adj: Dict[int, Set[int]] = defaultdict(set)
            for a_id, b_id in through.objects.values_list(a_att, b_att).iterator(chunk_size=20000):
                if a_id == b_id:
                    continue
                adj[a_id].add(b_id)
                adj[b_id].add(a_id)

            seen: Set[int] = set()
            for node in list(adj.keys()):
                if node in seen:
                    continue
                q = deque([node])
                seen.add(node)
                comp: List[int] = []
                while q:
                    x = q.popleft()
                    comp.append(x)
                    for y in adj.get(x, ()):
                        if y not in seen:
                            seen.add(y)
                            q.append(y)

                if len(comp) < min_size:
                    continue

                ids = sorted(comp)
                existing = _existing_edges(through, a_att, b_att, ids)
                missing = _missing_directed_clique_edges(ids, existing)
                if missing:
                    total_missing_components += len(missing)
                    if not dry_run:
                        _bulk_add_edges(through, a_att, b_att, missing)

                components_count += 1

            # Part 2: for each filer, link all linked_contributors into a full directed clique
            qs = Contributor.objects.exclude(linked_filer_id=None).values_list("linked_filer_id", "id")
            if filer_id:
                qs = qs.filter(linked_filer_id=filer_id)
            qs = qs.order_by("linked_filer_id")

            cur_filer = None
            cur_ids: List[int] = []

            def flush_group():
                nonlocal filer_groups_count, total_missing_filers, cur_ids
                if len(cur_ids) < 2:
                    cur_ids = []
                    return
                ids = sorted(cur_ids)
                existing = _existing_edges(through, a_att, b_att, ids)
                missing = _missing_directed_clique_edges(ids, existing)
                if missing:
                    total_missing_filers += len(missing)
                    if not dry_run:
                        _bulk_add_edges(through, a_att, b_att, missing)
                filer_groups_count += 1
                cur_ids = []

            for lf_id, cid in qs.iterator(chunk_size=50000):
                if cur_filer is None:
                    cur_filer = lf_id
                if lf_id != cur_filer:
                    flush_group()
                    cur_filer = lf_id
                cur_ids.append(cid)

            flush_group()

            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(
            "components="
            + str(components_count)
            + " missing_component_edges="
            + str(total_missing_components)
            + " filer_groups="
            + str(filer_groups_count)
            + " missing_filer_edges="
            + str(total_missing_filers)
            + " dry_run="
            + str(dry_run)
        )
