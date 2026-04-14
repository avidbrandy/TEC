# TEC/management/commands/run_command_on_files.py
from __future__ import annotations

import os
from multiprocessing import get_context

import django
from django.core.management import BaseCommand, call_command
from django.db import close_old_connections, connections


def _pool_init(settings_module: str | None) -> None:
    if settings_module:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", settings_module)
    django.setup()
    close_old_connections()


def _worker(args: tuple[str, str]) -> None:
    command_name, file_arg = args
    close_old_connections()
    try:
        call_command(command_name, file_arg)
    finally:
        close_old_connections()
        connections.close_all()


class Command(BaseCommand):
    help = "Run a management command over N files using a process pool."

    def add_arguments(self, parser):
        parser.add_argument("command_name", help="Management command to run")
        parser.add_argument("--processes", type=int, default=6)
        parser.add_argument("--count", type=int, default=100)
        parser.add_argument(
            "--pattern",
            default="file_{n:02d}",
            help='e.g. "contribs_{n:02d}.csv" or "/path/contribs_{n:04d}.csv"',
        )
        parser.add_argument("--start", type=int, default=1)

    def handle(self, *args, **opts):
        command_name: str = opts["command_name"]
        procs: int = opts["processes"]
        count: int = opts["count"]
        start: int = opts["start"]
        pattern: str = opts["pattern"]

        files = [pattern.format(n=i) for i in range(start, start + count)]
        work = [(command_name, f) for f in files]

        settings_module = os.environ.get("DJANGO_SETTINGS_MODULE")

        ctx = get_context("spawn")
        with ctx.Pool(
            processes=procs,
            initializer=_pool_init,
            initargs=(settings_module,),
            maxtasksperchild=1,
        ) as pool:
            pool.map(_worker, work)
