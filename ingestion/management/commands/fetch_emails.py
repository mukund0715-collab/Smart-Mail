import imaplib
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ingestion.imap_client import IMAPConfigError, fetch_new_emails


class Command(BaseCommand):
    help = "Fetch new emails over IMAP and dispatch them into the processing pipeline."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Keep polling forever instead of fetching once.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=settings.IMAP_POLL_INTERVAL,
            help="Seconds between polls when using --loop (default: %(default)s).",
        )
        parser.add_argument(
            "--max",
            type=int,
            default=None,
            help="Maximum messages to fetch per poll (default: IMAP_MAX_PER_POLL).",
        )

    def handle(self, *args, **options):
        try:
            while True:
                try:
                    count = fetch_new_emails(options["max"])
                except IMAPConfigError as exc:
                    raise CommandError(str(exc))
                except (imaplib.IMAP4.error, OSError) as exc:
                    if not options["loop"]:
                        raise CommandError(f"IMAP error: {exc}")
                    # In loop mode a flaky network shouldn't kill the poller.
                    self.stderr.write(self.style.WARNING(f"IMAP error (will retry): {exc}"))
                else:
                    self.stdout.write(f"Fetched {count} new email(s).")

                if not options["loop"]:
                    break
                time.sleep(options["interval"])
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")
