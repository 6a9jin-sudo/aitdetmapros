"""Google provider fallback for expired ID tokens.

Google's OAuth token endpoint can return a valid access token alongside an
ID token that allauth rejects as expired. In that specific case, validate the
access token by requesting Google's UserInfo endpoint instead. All other ID
token verification errors continue to fail closed.
"""

from allauth.core.internal.deferred import jwt
from allauth.utils import build_absolute_uri
from allauth.socialaccount.providers.google.provider import GoogleProvider as DefaultGoogleProvider
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from allauth.socialaccount.providers.oauth2.views import OAuth2CallbackView
from django.urls import reverse


class UserInfoFallbackGoogleOAuth2Adapter(GoogleOAuth2Adapter):
    def get_callback_url(self, request, app):
        return build_absolute_uri(request, reverse("google_callback_fallback"))

    def complete_login(self, request, app, token, **kwargs):
        try:
            return super().complete_login(request, app, token, **kwargs)
        except OAuth2Error as error:
            if not isinstance(error.__cause__, jwt.ExpiredSignatureError):
                raise

            # Google validates the bearer access token and returns the verified
            # account profile over TLS. Do not trust or consume the expired JWT.
            data = self._fetch_user_info(token.token)
            return self.get_provider().sociallogin_from_response(request, data)


class GoogleProvider(DefaultGoogleProvider):
    package = "allauth.socialaccount.providers.google"
    oauth2_adapter_class = UserInfoFallbackGoogleOAuth2Adapter


google_callback_fallback = OAuth2CallbackView.adapter_view(
    UserInfoFallbackGoogleOAuth2Adapter
)
