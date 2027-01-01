from django.urls import path
from . import admin_views


urlpatterns = [

    path(
        "login/",
        admin_views.admin_login,
        name="admin_login"
    ),

    path(
        "",
        admin_views.admin_dashboard,
        name="admin_dashboard"
    ),

    path(
        "users/",
        admin_views.admin_users,
        name="admin_users"
    ),

    path(
        "machine-profiles/",
        admin_views.admin_machine_profiles,
        name="admin_machine_profiles"
    ),

    path(
        "machine-profiles/<int:machine_id>/",
        admin_views.admin_machine_profile_detail,
        name="admin_machine_profile_detail"
    ),

    path(
        "machine-analyses/<int:analysis_id>/audio/",
        admin_views.admin_machine_analysis_audio,
        name="admin_machine_analysis_audio"
    ),

    path(
        "machine-profiles/<int:machine_id>/delete/",
        admin_views.admin_delete_machine_profile,
        name="admin_delete_machine_profile"
    ),

    path(
        "users/add/",
        admin_views.admin_add_user,
        name="admin_add_user"
    ),

    path(
        "users/edit/<int:user_id>/",
        admin_views.admin_edit_user,
        name="admin_edit_user"
    ),

    path(
        "users/delete/<int:user_id>/",
        admin_views.admin_delete_user,
        name="admin_delete_user"
    ),

    path(
        "logout/",
        admin_views.admin_logout,
        name="admin_logout"
    ),

]