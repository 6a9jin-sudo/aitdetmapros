import logging
import mimetypes
from urllib.parse import urlencode

from django.http import FileResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import user_passes_test
from django.views.decorators.http import require_http_methods, require_POST
from django.db import DatabaseError, transaction
from django.db.models import Q, Count
from django.core.paginator import Paginator

from .models import (
    MachineAudioAnalysis,
    MachineProfile,
    UserProfile,
)
from .admin_forms import AdminUserForm
from .machine_services import (
    delete_machine_profile_and_files,
    delete_user_and_machine_assets,
)

logger = logging.getLogger(__name__)


# ==========================================
# ADMIN ACCESS PROTECTION
# ==========================================

def is_authorised_admin(user):

    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.is_superuser
    )


admin_required = user_passes_test(
    is_authorised_admin,
    login_url="/admin/login/"
)


# ==========================================
# ADMIN LOGIN
# ==========================================

def admin_login(request):

    if request.user.is_authenticated and is_authorised_admin(request.user):
        return redirect("admin_dashboard")

    if request.method == "POST":

        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")

        user = authenticate(
            request,
            username=email,
            password=password
        )

        if user is not None and is_authorised_admin(user):

            login(request, user)

            return redirect("admin_dashboard")

        messages.error(
            request,
            "Invalid administrator credentials or unauthorised account."
        )

    return render(request, "admin_login.html")


# ==========================================
# ADMIN DASHBOARD
# ==========================================

@admin_required
def admin_dashboard(request):

    total_users = User.objects.filter(
        is_superuser=False
    ).count()

    active_users = User.objects.filter(
        is_active=True,
        is_superuser=False
    ).count()

    inactive_users = User.objects.filter(
        is_active=False,
        is_superuser=False
    ).count()

    total_operators = UserProfile.objects.filter(
        role="Machine Operator",
        user__is_superuser=False,
    ).count()

    total_technicians = UserProfile.objects.filter(
        role="Maintenance Technician",
        user__is_superuser=False,
    ).count()

    total_admin_roles = UserProfile.objects.filter(
        role="Admin",
        user__is_superuser=False,
    ).count()

    recent_users = User.objects.filter(
        is_superuser=False
    ).order_by("-date_joined")[:5]

    context = {
        "total_users": total_users,
        "active_users": active_users,
        "inactive_users": inactive_users,
        "total_operators": total_operators,
        "total_technicians": total_technicians,
        "total_admin_roles": total_admin_roles,
        "recent_users": recent_users,
    }

    return render(
        request,
        "admin_dashboard.html",
        context
    )


# ==========================================
# VIEW AND SEARCH USERS
# ==========================================

@admin_required
def admin_users(request):
    if request.method == "POST":
        # Never infer a destructive action when the submitter's button value is
        # missing (for example, when a form is submitted by browser automation
        # or keyboard handling). Deletion must always be explicitly requested.
        # The hidden fallback is populated by the button click handler. It
        # keeps verification reliable in browsers that omit submitter values.
        bulk_action = request.POST.get("bulk_action") or request.POST.get("requested_action")
        selected_ids = request.POST.getlist("user_ids")
        if bulk_action in {"verify_technicians", "unverify_technicians"}:
            is_verified = bulk_action == "verify_technicians"
            updated_count = UserProfile.objects.filter(
                user_id__in=selected_ids,
                role="Maintenance Technician",
                user__is_superuser=False,
            ).update(is_verified=is_verified)
            if updated_count:
                status = "verified" if is_verified else "unverified"
                messages.success(
                    request,
                    f"Updated verification for {updated_count} maintenance technician(s) to {status}.",
                )
            else:
                messages.error(
                    request,
                    "Select at least one maintenance technician for this verification action.",
                )
        elif bulk_action == "delete_users":
            selected_users = list(
                User.objects.filter(
                    pk__in=selected_ids,
                    is_superuser=False,
                )
            )
            if not selected_users:
                messages.error(request, "Select at least one user to delete.")
            else:
                for selected_user in selected_users:
                    delete_user_and_machine_assets(selected_user)
                messages.success(
                    request,
                    f"Deleted {len(selected_users)} user account(s) and their associated machine data.",
                )
        else:
            messages.error(request, "Choose a user management action.")
        query = urlencode({
            key: value
            for key, value in {
                "search": request.POST.get("search", "").strip(),
                "role": request.POST.get("role", "").strip(),
                "status": request.POST.get("status", "").strip(),
            }.items()
            if value
        })
        return redirect(f"{request.path}?{query}" if query else request.path)

    search = request.GET.get("search", "").strip()
    role = request.GET.get("role", "")
    status = request.GET.get("status", "")

    users = User.objects.filter(
        is_superuser=False
    ).select_related(
        "userprofile"
    ).order_by("-date_joined")

    if search:

        users = users.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(email__icontains=search)
            | Q(username__icontains=search)
            | Q(userprofile__company__icontains=search)
        )

    if role:

        users = users.filter(
            userprofile__role=role
        )

    if status == "active":

        users = users.filter(is_active=True)

    elif status == "inactive":

        users = users.filter(is_active=False)

    paginator = Paginator(users, 10)

    page_number = request.GET.get("page")

    page_obj = paginator.get_page(page_number)

    context = {
        "page_obj": page_obj,
        "search": search,
        "selected_role": role,
        "selected_status": status,
        "role_choices": UserProfile.ROLE_CHOICES,
        "operator_count": UserProfile.objects.filter(
            role="Machine Operator",
            user__is_superuser=False,
        ).count(),
        "technician_count": UserProfile.objects.filter(
            role="Maintenance Technician",
            user__is_superuser=False,
        ).count(),
    }

    return render(
        request,
        "admin_users.html",
        context
    )


# ==========================================
# MACHINE PROFILE MANAGEMENT
# ==========================================

@admin_required
def admin_machine_profiles(request):
    if request.method == "POST":
        selected_ids = request.POST.getlist("machine_ids")
        selected_profiles = list(
            MachineProfile.objects.filter(pk__in=selected_ids)
        )
        if not selected_profiles:
            messages.error(request, "Select at least one machine profile to delete.")
        else:
            for profile in selected_profiles:
                delete_machine_profile_and_files(profile)
            messages.success(
                request,
                f"Deleted {len(selected_profiles)} machine profile(s) and their associated audio data.",
            )
        query = urlencode({
            key: value
            for key, value in {
                "technician": request.POST.get("technician", "").strip(),
                "company": request.POST.get("company", "").strip(),
                "sort": request.POST.get("sort", "").strip(),
            }.items()
            if value
        })
        return redirect(f"{request.path}?{query}" if query else request.path)

    selected_technician = request.GET.get(
        "technician",
        request.GET.get("user", ""),
    ).strip()
    selected_company = request.GET.get("company", "").strip()
    selected_sort = request.GET.get("sort", "newest").strip()
    profiles = MachineProfile.objects.select_related(
        "user",
        "user__userprofile",
    ).annotate(
        sample_count=Count("audio_samples", distinct=True),
        model_count=Count("audio_models", distinct=True),
        analysis_count=Count("audio_analyses", distinct=True),
    )

    if selected_technician and selected_technician.isdecimal():
        profiles = profiles.filter(user_id=selected_technician)
    elif selected_technician:
        selected_technician = ""

    if selected_company:
        profiles = profiles.filter(user__userprofile__company=selected_company)

    sort_options = {
        "newest": ("-created_at",),
        "oldest": ("created_at",),
        "name": ("name", "-created_at"),
        "technician": ("user__last_name", "user__first_name", "name"),
        "company": ("user__userprofile__company", "name"),
    }
    if selected_sort not in sort_options:
        selected_sort = "newest"
    profiles = profiles.order_by(*sort_options[selected_sort])

    summary = profiles.aggregate(
        total_profiles=Count("pk", distinct=True),
        total_samples=Count("audio_samples", distinct=True),
        total_models=Count("audio_models", distinct=True),
        total_analyses=Count("audio_analyses", distinct=True),
    )

    return render(request, "admin_machine_profiles.html", {
        "machine_profiles": profiles,
        "technicians": UserProfile.objects.filter(
            role="Maintenance Technician",
            user__is_superuser=False,
        ).select_related("user").order_by("user__last_name", "user__first_name"),
        "companies": sorted({
            profile.company_display
            for profile in UserProfile.objects.filter(
                role="Maintenance Technician",
                user__is_superuser=False,
            ).select_related("user")
            if profile.company_display
        }, key=str.casefold),
        "selected_technician": selected_technician,
        "selected_company": selected_company,
        "selected_sort": selected_sort,
        "sort_options": [
            ("newest", "Newest first"),
            ("oldest", "Oldest first"),
            ("name", "Machine name"),
            ("technician", "Technician name"),
            ("company", "Company name"),
        ],
        **summary,
    })


@admin_required
def admin_machine_profile_detail(request, machine_id):
    machine = get_object_or_404(
        MachineProfile.objects.select_related("user", "user__userprofile"),
        pk=machine_id,
    )
    samples = machine.audio_samples.select_related("user").all()
    models = machine.audio_models.all()
    analyses = machine.audio_analyses.select_related(
        "user",
        "model",
    ).all()
    latest_model = models.first()

    return render(request, "admin_machine_profile_detail.html", {
        "machine": machine,
        "samples": samples,
        "models": models,
        "analyses": analyses,
        "latest_model": latest_model,
        "model_is_current": (
            latest_model is not None
            and latest_model.audio_revision == machine.audio_revision
        ),
    })


@admin_required
def admin_machine_analysis_audio(request, analysis_id):
    analysis = get_object_or_404(MachineAudioAnalysis, pk=analysis_id)
    content_type = (
        mimetypes.guess_type(analysis.audio.name)[0]
        or "application/octet-stream"
    )
    return FileResponse(
        analysis.audio.open("rb"),
        content_type=content_type,
    )


@admin_required
@require_http_methods(["GET", "POST"])
def admin_delete_machine_profile(request, machine_id):
    machine = get_object_or_404(
        MachineProfile.objects.select_related("user"),
        pk=machine_id,
    )

    if request.method == "POST":
        machine_name = delete_machine_profile_and_files(machine)
        messages.success(
            request,
            f"{machine_name} and its shared audio data were deleted.",
        )
        return redirect("admin_machine_profiles")

    return render(request, "admin_machine_profile_delete.html", {
        "machine": machine,
        "sample_count": machine.audio_samples.count(),
        "model_count": machine.audio_models.count(),
        "analysis_count": machine.audio_analyses.count(),
    })


# ==========================================
# ADD NEW USER
# ==========================================

@admin_required
def admin_add_user(request):

    if request.method == "POST":

        form = AdminUserForm(request.POST)

        if form.is_valid():

            try:

                with transaction.atomic():

                    email = form.cleaned_data["email"]

                    user = User.objects.create_user(
                        username=email,
                        email=email,
                        password=form.cleaned_data["password"],
                        first_name=form.cleaned_data["first_name"],
                        last_name=form.cleaned_data["last_name"],
                        is_active=form.cleaned_data["is_active"]
                    )

                    UserProfile.objects.create(
                        user=user,
                        phone=form.cleaned_data["phone"],
                        company=form.cleaned_data["company"],
                        role=form.cleaned_data["role"]
                    )

                messages.success(
                    request,
                    "New user created successfully."
                )

                return redirect("admin_users")

            except DatabaseError:
                logger.exception("Failed to create an administrator-managed user.")

                messages.error(
                    request,
                    "Unable to create user. Please try again."
                )

    else:

        form = AdminUserForm()

    return render(
        request,
        "admin_user_form.html",
        {
            "form": form,
            "page_title": "Add New User",
            "button_text": "Create User",
        }
    )


# ==========================================
# EDIT USER
# ==========================================

@admin_required
def admin_edit_user(request, user_id):

    user = get_object_or_404(
        User.objects.exclude(is_superuser=True),
        id=user_id
    )

    profile = get_object_or_404(
        UserProfile,
        user=user
    )

    if request.method == "POST":

        form = AdminUserForm(
            request.POST,
            instance=user
        )

        if form.is_valid():

            try:

                with transaction.atomic():

                    user.first_name = form.cleaned_data["first_name"]
                    user.last_name = form.cleaned_data["last_name"]
                    user.email = form.cleaned_data["email"]
                    user.username = form.cleaned_data["email"]
                    user.is_active = form.cleaned_data["is_active"]

                    new_password = form.cleaned_data["password"]

                    if new_password:
                        user.set_password(new_password)

                    user.save()

                    profile.phone = form.cleaned_data["phone"]
                    profile.company = form.cleaned_data["company"]
                    profile.role = form.cleaned_data["role"]

                    profile.save()

                messages.success(
                    request,
                    "User details updated successfully."
                )

                return redirect("admin_users")

            except DatabaseError:
                logger.exception("Failed to update an administrator-managed user.")

                messages.error(
                    request,
                    "Unable to update user. Please try again."
                )

    else:

        form = AdminUserForm(instance=user)

    return render(
        request,
        "admin_user_form.html",
        {
            "form": form,
            "page_title": "Edit User",
            "button_text": "Save Changes",
            "editing_user": user,
        }
    )


# ==========================================
# DELETE USER
# ==========================================

@admin_required
def admin_delete_user(request, user_id):

    user = get_object_or_404(
        User.objects.exclude(is_superuser=True),
        id=user_id
    )

    if request.method == "POST":

        delete_user_and_machine_assets(user)

        messages.success(
            request,
            "User account and its associated machine data were deleted."
        )

        return redirect("admin_users")

    return render(
        request,
        "admin_user_delete.html",
        {
            "target_user": user,
            "owned_machine_count": user.machine_profiles.count(),
            "contributed_sample_count": (
                user.machine_audio_samples.count()
            ),
            "analysis_count": user.machine_audio_analyses.count(),
        }
    )


# ==========================================
# ADMIN LOGOUT
# ==========================================

@admin_required
@require_POST
def admin_logout(request):

    logout(request)

    return redirect("admin_login")
