import logging
import mimetypes
import threading
from datetime import timedelta

from django.conf import settings
from django.http import FileResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.http import require_GET
from django.db import (
    DatabaseError,
    IntegrityError,
    close_old_connections,
    transaction,
)
from django.db.models import Avg, Count, F, FloatField, Value
from django.db.models.functions import Coalesce
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth import update_session_auth_hash
from django.utils import timezone

from .models import (
    MachineAudioAnalysis,
    MachineAudioSample,
    MachineAudioTrainingJob,
    MachineProfile,
    MachineProfileRating,
    UserProfile,
)
from .forms import (
    MachineAudioAnalysisForm,
    MachineAudioSampleForm,
    MachineProfileForm,
    MachineProfileRatingForm,
    RegistrationForm,
    ProfileUpdateForm,
)
from .audio_analysis import (
    AudioProcessingError,
    InsufficientTrainingData,
    predict_audio,
    train_machine_model,
)
from .machine_services import (
    delete_machine_profile_and_files,
    delete_user_and_machine_assets,
)
from .report_generation import build_machine_analysis_pdf

logger = logging.getLogger(__name__)

MAINTENANCE_TECHNICIAN = "Maintenance Technician"
MACHINE_OPERATOR = "Machine Operator"


def _user_role(user):
    return UserProfile.objects.filter(user=user).values_list("role", flat=True).first()


def _update_training_job(job_id, **changes):
    changes["updated_at"] = timezone.now()
    MachineAudioTrainingJob.objects.filter(pk=job_id).update(**changes)


def _run_machine_audio_training(job_id):
    close_old_connections()
    try:
        job = MachineAudioTrainingJob.objects.select_related("machine").get(
            pk=job_id,
        )
        _update_training_job(
            job_id,
            status=MachineAudioTrainingJob.Status.RUNNING,
            progress=1,
            stage="Preparing labeled recordings…",
        )

        def report_progress(update):
            _update_training_job(
                job_id,
                progress=update["progress"],
                stage=update["message"],
            )

        try:
            trained_model = train_machine_model(
                job.machine,
                progress_callback=report_progress,
            )
        except (AudioProcessingError, InsufficientTrainingData) as error:
            _update_training_job(
                job_id,
                status=MachineAudioTrainingJob.Status.FAILED,
                stage="Training could not finish",
                error_message=str(error),
            )
        except Exception:
            logger.exception("Machine audio training job %s failed.", job_id)
            _update_training_job(
                job_id,
                status=MachineAudioTrainingJob.Status.FAILED,
                stage="Training failed",
                error_message=(
                    "The server could not finish training. Please retry; "
                    "if this continues, contact the administrator."
                ),
            )
        else:
            _update_training_job(
                job_id,
                status=MachineAudioTrainingJob.Status.COMPLETED,
                progress=100,
                stage="Training complete",
                trained_model=trained_model,
                error_message="",
            )
    except Exception:
        logger.exception("Could not run machine audio training job %s.", job_id)
        try:
            _update_training_job(
                job_id,
                status=MachineAudioTrainingJob.Status.FAILED,
                stage="Training failed",
                error_message=(
                    "The server could not start or finish training. "
                    "Please retry; if this continues, contact the administrator."
                ),
            )
        except Exception:
            logger.exception(
                "Could not save the failure status for training job %s.",
                job_id,
            )
    finally:
        close_old_connections()


def _training_job_status_url(machine_id, job_id):
    return reverse(
        "machine_audio_training_status",
        kwargs={"machine_id": machine_id, "job_id": job_id},
    )


def _start_machine_audio_training(machine, user):
    try:
        with transaction.atomic():
            job = MachineAudioTrainingJob.objects.create(
                machine=machine,
                user=user,
                stage="Preparing labeled recordings…",
            )
    except IntegrityError:
        active_job = MachineAudioTrainingJob.objects.filter(
            machine=machine,
            status__in=[
                MachineAudioTrainingJob.Status.QUEUED,
                MachineAudioTrainingJob.Status.RUNNING,
            ],
        ).first()
        if active_job is None:
            raise
        job = active_job
    else:
        start_error = []

        def start_worker():
            worker = threading.Thread(
                target=_run_machine_audio_training,
                args=(job.pk,),
                daemon=True,
            )
            try:
                worker.start()
            except RuntimeError:
                logger.exception(
                    "Could not start machine audio training job %s.",
                    job.pk,
                )
                error_message = "The server is busy. Please retry training."
                start_error.append(error_message)
                _update_training_job(
                    job.pk,
                    status=MachineAudioTrainingJob.Status.FAILED,
                    stage="Training could not start",
                    error_message=error_message,
                )

        transaction.on_commit(start_worker)
        if start_error:
            return JsonResponse({"message": start_error[0]}, status=503)

    response = JsonResponse({
        "status_url": _training_job_status_url(machine.pk, job.pk),
    }, status=202)
    response["Cache-Control"] = "no-store"
    return response


# ==========================================
# HOMEPAGE
# ==========================================

def index(request):

    profile = None

    if request.user.is_authenticated:
        profile = UserProfile.objects.filter(
            user=request.user
        ).first()

    return render(request, "index.html", {
        "profile": profile
    })


@login_required
def machine_profiles(request):
    role = _user_role(request.user)
    if request.method == "POST" and role != MAINTENANCE_TECHNICIAN:
        return HttpResponseForbidden("Only maintenance technicians can add machine profiles.")

    if request.method == "POST":
        form = MachineProfileForm(request.POST, request.FILES)
        if form.is_valid():
            machine_profile = form.save(commit=False)
            machine_profile.user = request.user
            machine_profile.save()
            messages.success(request, "Machine profile added successfully.")
            return redirect("machine_profiles")
    elif role == MAINTENANCE_TECHNICIAN:
        form = MachineProfileForm()
    else:
        form = None

    profiles = (
        MachineProfile.objects.select_related("user", "user__userprofile")
        .annotate(
            average_rating=Coalesce(
                Avg("ratings__stars"),
                Value(0.0),
                output_field=FloatField(),
            ),
            rating_count=Count("ratings"),
        )
        .order_by("-average_rating", "-rating_count", "-created_at")
    )
    return render(request, "machine_profiles.html", {
        "form": form,
        "machine_profiles": profiles,
        "is_technician": role == MAINTENANCE_TECHNICIAN,
    })


@login_required
def machine_profile_detail(request, machine_id):
    machine = get_object_or_404(
        MachineProfile.objects.select_related("user", "user__userprofile"),
        pk=machine_id,
    )
    role = _user_role(request.user)
    is_technician = role == MAINTENANCE_TECHNICIAN
    is_operator = role == MACHINE_OPERATOR
    can_manage_machine = is_technician and machine.user_id == request.user.pk
    can_rate_machine = is_operator or (
        is_technician and machine.user_id != request.user.pk
    )
    sample_counts = {
        "normal": machine.audio_samples.filter(label="normal").count(),
        "abnormal": machine.audio_samples.filter(label="abnormal").count(),
    }
    sample_form = MachineAudioSampleForm()
    analysis_form = MachineAudioAnalysisForm()
    user_rating = MachineProfileRating.objects.filter(
        machine=machine,
        user=request.user,
    ).first()
    rating_summary = machine.ratings.aggregate(
        average_rating=Coalesce(
            Avg("stars"),
            Value(0.0),
            output_field=FloatField(),
        ),
        rating_count=Count("pk"),
    )
    rating_form = MachineProfileRatingForm(
        initial={"stars": user_rating.stars} if user_rating else None,
    )
    analysis_result = None

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "add_sample":
            if not can_manage_machine:
                return HttpResponseForbidden(
                    "Only the maintenance technician who created this profile can add reference recordings."
                )
            sample_form = MachineAudioSampleForm(request.POST, request.FILES)
            if sample_form.is_valid():
                sample = sample_form.save(commit=False)
                sample.machine = machine
                sample.user = request.user
                with transaction.atomic():
                    sample.save()
                    MachineProfile.objects.filter(pk=machine.pk).update(
                        audio_revision=F("audio_revision") + 1
                    )
                messages.success(request, "Reference recording added.")
                return redirect("machine_profile_detail", machine_id=machine.pk)

        elif action == "delete_sample":
            if not can_manage_machine:
                return HttpResponseForbidden(
                    "Only the maintenance technician who created this profile can remove reference recordings."
                )
            sample = get_object_or_404(
                machine.audio_samples,
                pk=request.POST.get("sample_id"),
                user=request.user,
            )
            sample_file = sample.audio
            with transaction.atomic():
                sample.delete()
                MachineProfile.objects.filter(pk=machine.pk).update(
                    audio_revision=F("audio_revision") + 1
                )
            sample_file.delete(save=False)
            messages.success(request, "Reference recording removed.")
            return redirect("machine_profile_detail", machine_id=machine.pk)

        elif action == "train":
            if not can_manage_machine:
                return HttpResponseForbidden(
                    "Only the maintenance technician who created this profile can train its model."
                )
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                return _start_machine_audio_training(machine, request.user)
            try:
                trained_model = train_machine_model(machine)
            except (AudioProcessingError, InsufficientTrainingData) as error:
                messages.error(request, str(error))
            else:
                messages.success(
                    request,
                    f"Model version {trained_model.version} trained from "
                    f"{trained_model.normal_sample_count + trained_model.abnormal_sample_count} "
                    "labeled recordings.",
                )
            return redirect("machine_profile_detail", machine_id=machine.pk)

        elif action == "analyze":
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            if role not in {MAINTENANCE_TECHNICIAN, MACHINE_OPERATOR}:
                return HttpResponseForbidden(
                    "Only machine operators and maintenance technicians can test machine sounds."
                )
            analysis_form = MachineAudioAnalysisForm(request.POST, request.FILES)
            trained_model = machine.audio_models.first()
            if not trained_model or trained_model.audio_revision != machine.audio_revision:
                error_message = (
                    "Train a current model before testing. Reference samples changed since the last training."
                )
                if is_ajax:
                    return JsonResponse({"message": error_message}, status=409)
                messages.error(
                    request,
                    error_message,
                )
                return redirect("machine_profile_detail", machine_id=machine.pk)

            if analysis_form.is_valid():
                audio = analysis_form.cleaned_data["audio"]
                try:
                    prediction, normal_score, abnormal_score = predict_audio(
                        trained_model,
                        audio,
                    )
                except AudioProcessingError as error:
                    if is_ajax:
                        return JsonResponse({"message": str(error)}, status=422)
                    analysis_form.add_error("audio", str(error))
                else:
                    analysis = MachineAudioAnalysis.objects.create(
                        machine=machine,
                        user=request.user,
                        model=trained_model,
                        audio=audio,
                        prediction=prediction,
                        normal_score=normal_score,
                        abnormal_score=abnormal_score,
                    )
                    redirect_url = (
                        f"{reverse('machine_profile_detail', args=[machine.pk])}"
                        f"?analysis={analysis.pk}"
                    )
                    if is_ajax:
                        return JsonResponse({
                            "redirect_url": redirect_url,
                            "message": "Sound analysis completed.",
                        })
                    messages.success(request, "Sound analysis completed.")
                    return redirect(redirect_url)
            elif is_ajax:
                return JsonResponse({
                    "message": "Choose a supported audio recording and try again.",
                    "errors": analysis_form.errors.get_json_data(),
                }, status=400)

        elif action == "rate":
            if not can_rate_machine:
                return HttpResponseForbidden(
                    "Only machine operators and technicians who did not create this profile can rate machine profiles."
                )
            rating_form = MachineProfileRatingForm(request.POST)
            analysis = get_object_or_404(
                MachineAudioAnalysis,
                pk=request.POST.get("analysis_id"),
                machine=machine,
                user=request.user,
            )
            if rating_form.is_valid():
                MachineProfileRating.objects.update_or_create(
                    machine=machine,
                    user=request.user,
                    defaults={
                        "stars": rating_form.cleaned_data["stars"],
                        "analysis": analysis,
                    },
                )
                messages.success(request, "Your machine profile rating was saved.")
                return redirect(
                    f"{reverse('machine_profile_detail', args=[machine.pk])}"
                    f"?analysis={analysis.pk}"
                )
            messages.error(
                request,
                "Choose a rating from one to five stars before submitting.",
            )
            analysis_result = analysis

        else:
            messages.error(request, "Choose a valid machine action.")
            return redirect("machine_profile_detail", machine_id=machine.pk)

    analysis_id = request.GET.get("analysis")
    if analysis_id:
        analysis_result = get_object_or_404(
            MachineAudioAnalysis,
            pk=analysis_id,
            machine=machine,
            user=request.user,
        )

    latest_model = machine.audio_models.first()
    trained_model = (
        latest_model
        if latest_model and latest_model.audio_revision == machine.audio_revision
        else None
    )

    return render(request, "machine_detail.html", {
        "machine": machine,
        "sample_form": sample_form,
        "analysis_form": analysis_form,
        "sample_counts": sample_counts,
        "trained_model": trained_model,
        "latest_model": latest_model,
        "analysis_result": analysis_result,
        "is_technician": is_technician,
        "is_operator": is_operator,
        "can_manage_machine": can_manage_machine,
        "can_rate_machine": can_rate_machine,
        "rating_form": rating_form,
        "user_rating": user_rating,
        "average_rating": rating_summary["average_rating"],
        "rating_count": rating_summary["rating_count"],
        "analysis_history": machine.audio_analyses.filter(
            user=request.user
        ).select_related("model")[:10],
    })


@login_required
@require_GET
def machine_audio_training_status(request, machine_id, job_id):
    machine = get_object_or_404(MachineProfile, pk=machine_id)
    if machine.user_id != request.user.pk:
        return HttpResponseForbidden(
            "Only the maintenance technician who created this profile can view its training status."
        )
    job = MachineAudioTrainingJob.objects.filter(
        pk=job_id,
        machine=machine,
        user=request.user,
    ).first()
    if job is None:
        logger.warning(
            "Machine audio training job not found: job_id=%s machine_id=%s user_id=%s",
            job_id,
            machine.pk,
            request.user.pk,
        )
        return JsonResponse(
            {
                "message": (
                    "This training job is no longer available. Reload the "
                    "machine page and retry. If this keeps happening, make "
                    "sure Render uses a persistent database."
                ),
            },
            status=404,
        )
    if (
        job.status in {
            MachineAudioTrainingJob.Status.QUEUED,
            MachineAudioTrainingJob.Status.RUNNING,
        }
        and job.updated_at < timezone.now() - timedelta(minutes=10)
    ):
        _update_training_job(
            job.pk,
            status=MachineAudioTrainingJob.Status.FAILED,
            stage="Training stopped unexpectedly",
            error_message=(
                "Training stopped before it could finish. Please retry; "
                "if this continues, contact the administrator."
            ),
        )
        job.refresh_from_db()

    result = {
        "status": job.status,
        "progress": job.progress,
        "message": job.stage,
        "error": job.error_message,
    }
    if job.status == MachineAudioTrainingJob.Status.COMPLETED:
        result["redirect_url"] = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": machine.pk},
        )
    response = JsonResponse(result)
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_http_methods(["GET"])
def machine_analysis_report(request, analysis_id):
    if _user_role(request.user) not in {MAINTENANCE_TECHNICIAN, MACHINE_OPERATOR}:
        return HttpResponseForbidden(
            "Only machine operators and maintenance technicians can view test reports."
        )
    analysis = get_object_or_404(
        MachineAudioAnalysis.objects.select_related(
            "machine",
            "machine__user",
            "model",
            "user",
        ),
        pk=analysis_id,
        user=request.user,
    )
    technician_profile = UserProfile.objects.filter(
        user=analysis.machine.user,
    ).first()
    return render(request, "machine_test_report.html", {
        "analysis": analysis,
        "machine": analysis.machine,
        "technician_name": (
            analysis.machine.user.get_full_name()
            or analysis.machine.user.username
        ),
        "company_name": (
            technician_profile.company_display or "Not provided"
            if technician_profile
            else "Not provided"
        ),
        "generated_at": timezone.localtime(),
    })


@login_required
@require_http_methods(["GET"])
def download_machine_analysis_report(request, analysis_id):
    if _user_role(request.user) not in {MAINTENANCE_TECHNICIAN, MACHINE_OPERATOR}:
        return HttpResponseForbidden(
            "Only machine operators and maintenance technicians can download test reports."
        )
    analysis = get_object_or_404(
        MachineAudioAnalysis.objects.select_related(
            "machine",
            "machine__user",
            "model",
            "user",
        ),
        pk=analysis_id,
        user=request.user,
    )
    technician_profile = UserProfile.objects.filter(
        user=analysis.machine.user,
    ).first()
    technician_name = (
        analysis.machine.user.get_full_name()
        or analysis.machine.user.username
    )
    company_name = (
        technician_profile.company_display or "Not provided"
        if technician_profile
        else "Not provided"
    )
    tester_profile = UserProfile.objects.filter(user=analysis.user).first()
    tester_details = {
        "Name": analysis.user.get_full_name() or "Not provided",
        "Email": analysis.user.email,
        "Role": (
            tester_profile.get_role_display()
            if tester_profile
            else "Not provided"
        ),
        "Company": (
            tester_profile.company_display or "Not provided"
            if tester_profile
            else "Not provided"
        ),
        "Phone": tester_profile.phone if tester_profile else "Not provided",
    }
    report_file = build_machine_analysis_pdf(
        analysis,
        technician_name,
        company_name,
        tester_details,
    )
    return FileResponse(
        report_file,
        content_type="application/pdf",
        as_attachment=True,
        filename=f"machine-{analysis.machine_id}-test-{analysis.pk}.pdf",
    )


@login_required
def machine_audio_sample(request, sample_id):
    sample = get_object_or_404(MachineAudioSample, pk=sample_id)
    if (
        _user_role(request.user) != MAINTENANCE_TECHNICIAN
        or sample.machine.user_id != request.user.pk
    ):
        return HttpResponseForbidden(
            "Only the maintenance technician who created this profile can access its reference recordings."
        )
    content_type = mimetypes.guess_type(sample.audio.name)[0] or "application/octet-stream"
    return FileResponse(
        sample.audio.open("rb"),
        content_type=content_type,
    )


@login_required
@require_http_methods(["GET", "POST"])
def delete_machine_profile(request, machine_id):
    machine = get_object_or_404(
        MachineProfile,
        pk=machine_id,
        user=request.user,
    )
    if _user_role(request.user) != MAINTENANCE_TECHNICIAN:
        return HttpResponseForbidden(
            "Only maintenance technicians can delete machine profiles."
        )

    if request.method == "GET":
        return render(request, "machine_profile_delete.html", {
            "machine": machine,
        })

    machine_name = delete_machine_profile_and_files(machine)

    messages.success(
        request,
        f"{machine_name} and its shared audio data were deleted.",
    )
    return redirect("machine_profiles")


# ==========================================
# REGISTRATION
# ==========================================

def register(request):

    if request.user.is_authenticated:
        return redirect("index")

    if request.method == "POST":

        form = RegistrationForm(request.POST)

        if form.is_valid():

            data = form.cleaned_data

            try:

                with transaction.atomic():

                    user = User.objects.create_user(
                        username=data["email"],
                        email=data["email"],
                        password=data["password"],
                        first_name=data["first_name"],
                        last_name=data["last_name"],
                    )

                    UserProfile.objects.create(
                        user=user,
                        phone=data["phone"],
                        company=data["company"],
                        role=data["role"],
                    )

                messages.success(
                    request,
                    "Your account has been created successfully. Please log in."
                )

                return redirect("login")

            except DatabaseError:
                logger.exception("Failed to create a registered user.")

                messages.error(
                    request,
                    "Something went wrong while creating your account."
                )

    else:

        form = RegistrationForm()

    return render(request, "register.html", {
        "form": form,
        "google_oauth_enabled": settings.GOOGLE_OAUTH_ENABLED,
    })


# ==========================================
# LOGIN
# ==========================================

def user_login(request):

    if request.user.is_authenticated:
        return redirect("index")

    if request.method == "POST":

        email_or_username = request.POST.get(
            "email", ""
        ).strip()

        password = request.POST.get("password", "")

        user_obj = User.objects.filter(
            email__iexact=email_or_username
        ).first()

        username = (
            user_obj.username
            if user_obj
            else email_or_username
        )

        user = authenticate(
            request,
            username=username,
            password=password
        )

        if user is not None:

            login(request, user)

            if user.is_staff and user.is_superuser:
                return redirect("admin:index")

            return redirect("index")

        messages.error(
            request,
            "Invalid email or password."
        )

    return render(request, "login.html", {
        "google_oauth_enabled": settings.GOOGLE_OAUTH_ENABLED,
    })


# ==========================================
# LOGOUT
# ==========================================

@login_required
@require_POST
def user_logout(request):

    logout(request)

    messages.success(
        request,
        "You have been logged out successfully."
    )

    return redirect("index")


@login_required
def serve_profile_picture(request, picture_name):
    profile = get_object_or_404(
        UserProfile,
        user=request.user,
        profile_picture=f"profile_pictures/{picture_name}",
    )
    content_type = mimetypes.guess_type(profile.profile_picture.name)[0]
    if content_type not in {"image/jpeg", "image/png", "image/webp"}:
        return HttpResponseForbidden("Unsupported profile picture format.")
    return FileResponse(
        profile.profile_picture.open("rb"),
        content_type=content_type,
    )


@login_required
def serve_machine_profile_image(request, image_name):
    machine = get_object_or_404(
        MachineProfile,
        image=f"machine_profiles/{image_name}",
    )
    content_type = mimetypes.guess_type(machine.image.name)[0]
    if content_type not in {"image/jpeg", "image/png", "image/webp"}:
        return HttpResponseForbidden("Unsupported machine image format.")
    return FileResponse(
        machine.image.open("rb"),
        content_type=content_type,
    )


# ==========================================
# USER PROFILE
# ==========================================

@login_required
def user_profile(request):

    profile, created = UserProfile.objects.get_or_create(
        user=request.user,
        defaults={
            "phone": "",
            "company": "",
            "role": "Machine Operator",
        }
    )
    password_form_class = (
        PasswordChangeForm
        if request.user.has_usable_password()
        else SetPasswordForm
    )

    if request.method == "POST":

        form_type = request.POST.get("form_type")

        # ----------------------------------
        # UPDATE PROFILE
        # ----------------------------------

        if form_type == "profile":

            profile_form = ProfileUpdateForm(
                request.POST,
                request.FILES,
                user=request.user,
                profile=profile
            )

            if profile_form.is_valid():

                profile_form.save()

                messages.success(
                    request,
                    "Your profile has been updated successfully."
                )

                return redirect("profile")

            password_form = password_form_class(user=request.user)

        # ----------------------------------
        # CHANGE PASSWORD
        # ----------------------------------

        elif form_type == "password":

            password_form = password_form_class(user=request.user, data=request.POST)

            profile_form = ProfileUpdateForm(
                user=request.user,
                profile=profile
            )

            if password_form.is_valid():

                user = password_form.save()

                update_session_auth_hash(
                    request,
                    user
                )

                messages.success(
                    request,
                    "Your password has been changed successfully."
                )

                return redirect("profile")

            else:

                messages.error(
                    request,
                    "Please correct the password form errors."
                )

        else:

            profile_form = ProfileUpdateForm(
                user=request.user,
                profile=profile
            )

            password_form = password_form_class(user=request.user)

    else:

        profile_form = ProfileUpdateForm(
            user=request.user,
            profile=profile
        )

        password_form = password_form_class(user=request.user)

    return render(request, "profile.html", {
        "profile": profile,
        "profile_form": profile_form,
        "password_form": password_form,
        "has_password": request.user.has_usable_password(),
    })


@login_required
@require_http_methods(["GET", "POST"])
def delete_account(request):
    session_key = "account_deletion_confirmed"
    step = "confirm"

    if request.method == "GET":
        request.session.pop(session_key, None)
    elif request.POST.get("stage") == "confirm":
        if request.POST.get("confirm_deletion") != "yes":
            messages.error(request, "Confirm that you want to delete your account.")
        else:
            request.session[session_key] = True
            step = "password"
    elif request.POST.get("stage") == "password":
        if not request.session.get(session_key):
            messages.error(request, "Confirm account deletion before continuing.")
            return redirect("delete_account")

        password = request.POST.get("password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if not request.user.has_usable_password():
            messages.error(
                request,
                "Set an account password before deleting your account.",
            )
            step = "password"
        elif password != confirm_password:
            messages.error(request, "The passwords do not match.")
            step = "password"
        elif not request.user.check_password(password):
            messages.error(request, "The account password is incorrect.")
            step = "password"
        else:
            user = request.user
            delete_user_and_machine_assets(user)
            logout(request)
            messages.success(request, "Your account has been permanently deleted.")
            return redirect("index")
    else:
        messages.error(request, "Confirm account deletion before continuing.")
        return redirect("delete_account")

    return render(request, "delete_account.html", {
        "step": step,
    })