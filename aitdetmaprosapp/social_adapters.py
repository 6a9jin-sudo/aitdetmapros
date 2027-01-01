import logging

from django.contrib import messages
from django.shortcuts import redirect

from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter


logger = logging.getLogger("django.server")


class GoogleSocialAccountAdapter(DefaultSocialAccountAdapter):
    """Keep Google registration and sign-in paths clear for existing users."""

    def pre_social_login(self, request, sociallogin):
        if (
            sociallogin.account.provider == "google"
            and sociallogin.state.get("process") == "signup"
            and sociallogin.is_existing
        ):
            messages.info(
                request,
                "This Google account is already registered. Please sign in instead.",
            )
            raise ImmediateHttpResponse(redirect("login"))

    def on_authentication_error(
        self,
        request,
        provider,
        error=None,
        exception=None,
        extra_context=None,
    ):
        if provider.id == "google" and exception is not None:
            # The callback access log only records allauth's generic 401. Keep
            # the provider reason in the server log, never in the public page.
            cause = exception.__cause__
            cause_text = (
                f"{type(cause).__name__}: {cause}"
                if cause is not None
                else "none"
            )
            logger.error(
                "Google OAuth callback failed (%s): %s; cause=%s",
                type(exception).__name__,
                exception,
                cause_text,
            )
            if isinstance(extra_context, dict):
                extra_context["auth_error_cause"] = cause_text
        return super().on_authentication_error(
            request,
            provider,
            error=error,
            exception=exception,
            extra_context=extra_context,
        )
