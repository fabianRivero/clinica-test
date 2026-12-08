"""Load a clinic's real baseline from a JSON data file.

The heavy lifting lives in ``accounts.management._baselines.clinic_data``;
this command owns the CLI, the dry-run default and the transaction.

    python manage.py load_clinic_data --file /var/lib/clinica/clinica.json

is a dry run: it validates the whole file and prints the plan. Add
``--execute`` to write.
"""

import json
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.management._baselines.clinic_data import (
    ClinicDataError,
    apply_plan,
    build_plan,
    read_payload,
    report_plan,
)


class Command(BaseCommand):
    help = (
        "Carga el baseline real de una clinica (sucursales, administradores, "
        "tratamientos, especialistas y fichas medicas) desde un archivo JSON. "
        "Sin --execute solo valida e informa."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            required=True,
            help="Archivo JSON con los datos de la clinica.",
        )
        parser.add_argument(
            "--execute",
            action="store_true",
            help="Escribe los datos. Sin este flag, solo valida e informa.",
        )

    def handle(self, *args, **options):
        try:
            payload = read_payload(options["file"])
            plan = build_plan(payload)
        except ClinicDataError as exc:
            raise CommandError(str(exc))

        self.stdout.write(report_plan(plan))

        if not options["execute"]:
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "Dry-run: no se escribio nada. Vuelve a correr con --execute para aplicar."
                )
            )
            return

        try:
            with transaction.atomic():
                apply_plan(plan)
        except ClinicDataError as exc:
            raise CommandError(str(exc))

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Datos de la clinica cargados."))
