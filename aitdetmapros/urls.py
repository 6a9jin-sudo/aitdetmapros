from django.urls import path, include
from django.contrib import admin
from django.views.generic import RedirectView
from aitdetmaprosapp.google_provider import google_callback_fallback

urlpatterns = [
    path("admin/", include("aitdetmaprosapp.admin_urls")),
    path("admin/", admin.site.urls),
    # Route Google's callback through the project adapter so an expired Google
    # ID token can be checked via Google's access-token-protected UserInfo API.
    path(
        "accounts/google/login/callback/",
        google_callback_fallback,
        name="google_callback_fallback",
    ),
    # Keep the legacy/local error URL working instead of returning a project
    # 404; the callback itself renders the themed error page with its context.
    path(
        "accounts/login/error/",
        RedirectView.as_view(
            pattern_name="login",
            permanent=False,
        ),
    ),
    path("accounts/", include("allauth.urls")),
    path("", include("aitdetmaprosapp.urls")),
]
