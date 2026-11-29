"""Set an account's console password; the password is read from standard input (never an argument)."""

import sys

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.services import find_by_email, set_password


class Command(BaseCommand):
    help = "Set the console password of an existing account (password on stdin)."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)

    def handle(self, *args, email, **options):
        password = sys.stdin.readline().rstrip("\n")
        if not password:
            raise CommandError("no password on stdin")
        account = find_by_email(email)
        if account is None:
            raise CommandError(f"no account with email {email}")
        set_password(account, password)
        account.save(update_fields=["password", "password_salt", "updated_at"])
        self.stdout.write(f"password set for {account.id}")
