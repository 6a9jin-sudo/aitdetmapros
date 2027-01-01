import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction


class Command(BaseCommand):
    help = "Create a superuser from optional DJANGO_BOOTSTRAP_ADMIN_* settings."

    def handle(self, *args, **options):
        email = os.environ.get("DJANGO_BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
        password = os.environ.get("DJANGO_BOOTSTRAP_ADMIN_PASSWORD", "")

        if not email and not password:
            self.stdout.write("Admin bootstrap skipped; credentials are not configured.")
            return
        if not email or not password:
            raise CommandError(
                "Set both DJANGO_BOOTSTRAP_ADMIN_EMAIL and "
                "DJANGO_BOOTSTRAP_ADMIN_PASSWORD."
            )

        try:
            validate_email(email)
        except ValidationError as error:
            raise CommandError("DJANGO_BOOTSTRAP_ADMIN_EMAIL must be a valid email.") from error

        user_model = get_user_model()
        username_field = user_model.USERNAME_FIELD
        max_username_length = user_model._meta.get_field(username_field).max_length
        if max_username_length and len(email) > max_username_length:
            raise CommandError(
                "DJANGO_BOOTSTRAP_ADMIN_EMAIL is too long for the username field."
            )

        username_match = user_model.objects.filter(
            **{f"{username_field}__iexact": email}
        ).first()
        email_match = user_model.objects.filter(email__iexact=email).first()
        if username_match or email_match:
            existing_user = username_match or email_match
            if (
                username_match is not None
                and email_match is not None
                and username_match.pk != email_match.pk
            ):
                raise CommandError(
                    "The configured email matches multiple existing accounts; "
                    "no account was changed."
                )
            if (
                existing_user.is_active
                and existing_user.is_staff
                and existing_user.is_superuser
            ):
                self.stdout.write("Bootstrap administrator already exists; unchanged.")
                return
            raise CommandError(
                "An account with the configured email already exists and will not "
                "be promoted."
            )

        candidate = user_model(**{username_field: email}, email=email)
        try:
            validate_password(password, user=candidate)
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error

        with transaction.atomic():
            user_model.objects.create_superuser(
                **{username_field: email},
                email=email,
                password=password,
            )

        self.stdout.write("Bootstrap administrator created.")
