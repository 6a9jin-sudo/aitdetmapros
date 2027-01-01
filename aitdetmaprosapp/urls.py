from django.urls import path
from . import views

from django.conf import settings
from django.conf.urls.static import static


urlpatterns = [

    # Homepage
    path(
        "",
        views.index,
        name="index"
    ),

    # Machine profiles
    path(
        "machine-profiles/",
        views.machine_profiles,
        name="machine_profiles"
    ),
    path(
        "machine-profiles/<int:machine_id>/",
        views.machine_profile_detail,
        name="machine_profile_detail",
    ),
    path(
        "machine-profiles/<int:machine_id>/analyze/",
        views.machine_profile_detail,
        name="machine_profile_analyze",
    ),
    path(
        "machine-profiles/<int:machine_id>/training/<int:job_id>/",
        views.machine_audio_training_status,
        name="machine_audio_training_status",
    ),
    path(
        "machine-analysis/<int:analysis_id>/report/",
        views.machine_analysis_report,
        name="machine_analysis_report",
    ),
    path(
        "machine-analysis/<int:analysis_id>/report/download/",
        views.download_machine_analysis_report,
        name="download_machine_analysis_report",
    ),
    path(
        "machine-profiles/<int:machine_id>/delete/",
        views.delete_machine_profile,
        name="delete_machine_profile",
    ),
    path(
        "machine-audio-samples/<int:sample_id>/audio/",
        views.machine_audio_sample,
        name="machine_audio_sample",
    ),

    # Registration
    path(
        "register/",
        views.register,
        name="register"
    ),

    # User Login
    path(
        "login/",
        views.user_login,
        name="login"
    ),

    # User Logout
    path(
        "logout/",
        views.user_logout,
        name="logout"
    ),

    # User Profile
    path(
        "profile/",
        views.user_profile,
        name="profile"
    ),
    path(
        "media/profile_pictures/<path:picture_name>",
        views.serve_profile_picture,
        name="serve_profile_picture",
    ),
    path(
        "media/machine_profiles/<path:image_name>",
        views.serve_machine_profile_image,
        name="serve_machine_profile_image",
    ),
    path(
        "profile/delete/",
        views.delete_account,
        name="delete_account",
    ),

]


# MEDIA FILES IN DEVELOPMENT

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )