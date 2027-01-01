#!/usr/bin/env python3
"""Delete alert event history older than --days (default 90).

Alert history (``AlertEvent``) is the email outbox and the audit trail behind the
alert history page (plan §16.2). Rows are written per transition and would grow
without bound, so they follow the same 90-day retention as the activity log
(``cleanup_audit_log``) and are invoked from ``data_retention.sh``.

Structure mirrors ``cleanup_old_data``: batched DELETEs so a large backlog cannot
lock the table for long, and the COUNT + DELETE are both inside a try/except so a
failure is logged/reported instead of aborting the rest of the daily run.
"""

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone

logger = logging.getLogger(__name__)

BATCH_SIZE = 10000
PROGRESS_INTERVAL = 10  # Report every N batches


class Command(BaseCommand):
    help = 'Delete alert events older than specified days (default: 90).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=90,
                            help='Retention period in days (default: 90)')
        parser.add_argument('--dry-run', action='store_true',
                            help='Preview without deleting')
        parser.add_argument('--verbose', action='store_true',
                            help='Show detailed statistics')

    def handle(self, *args, **options):
        days = options['days']
        dry_run = options['dry_run']
        verbose = options['verbose']
        cutoff = timezone.now() - timedelta(days=days)

        if dry_run:
            self.stdout.write(self.style.WARNING('DRY RUN — no changes will be made'))

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'Cleaning up alert events older than {days} days '
            f'(before {cutoff.strftime("%Y-%m-%d %H:%M")})'))

        total_deleted = 0
        batch_num = 0
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT COUNT(*) FROM alerts_alertevent WHERE created_at < %s',
                    [cutoff])
                row_count = cursor.fetchone()[0]

            if row_count == 0:
                if verbose:
                    self.stdout.write('  alerts_alertevent: nothing to delete')
                return

            if verbose or dry_run:
                self.stdout.write(f'  alerts_alertevent: {row_count:,} rows to delete')

            if dry_run:
                return

            with connection.cursor() as cursor:
                while True:
                    cursor.execute(
                        'DELETE FROM alerts_alertevent WHERE id IN ('
                        '  SELECT id FROM alerts_alertevent WHERE created_at < %s LIMIT %s)',
                        [cutoff, BATCH_SIZE])
                    deleted = cursor.rowcount
                    total_deleted += deleted
                    batch_num += 1

                    if verbose and batch_num % PROGRESS_INTERVAL == 0:
                        pct = (total_deleted / row_count * 100) if row_count else 100
                        self.stdout.write(
                            f'    batch {batch_num}: {total_deleted:,}/{row_count:,} ({pct:.1f}%)')

                    if deleted < BATCH_SIZE:
                        break

            self.stdout.write(self.style.SUCCESS(
                f'  alerts_alertevent: deleted {total_deleted:,} rows in '
                f'{batch_num} batches'))
        except Exception as e:
            self.stdout.write(self.style.ERROR(
                f'  alerts_alertevent: FAILED — {e}'))
            logger.exception('Cleanup failed for alerts_alertevent')
