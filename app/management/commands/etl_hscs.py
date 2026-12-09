from django.core.management.base import BaseCommand
import re

from .arnolds import migration_school as arnolds_school
from .arnolds import migration_library as arnolds_library
from .arnolds import migration_analytics as arnolds_analytics

from .hscs import migration_school_hscs as hscs_school
from .hscs import migration_library_hscs as hscs_library
from .hscs import migration_analytics_hscs as hscs_analytics


class Command(BaseCommand):

    help = "Run Arnold and HSCS ETL migrations"

    def handle(self, *args, **kwargs):

        self.stdout.write(
            self.style.WARNING("Starting ETL process...")
        )

        # HSCS ETL
        self.stdout.write(
            self.style.WARNING("Starting HSCS ETL...")
        )

        hscs_school.Command().handle()
        hscs_library.Command().handle()
        hscs_analytics.Command().handle()

        self.stdout.write(
            self.style.SUCCESS("HSCS ETL completed.")
        )
