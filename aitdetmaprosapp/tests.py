from io import BytesIO
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from PIL import Image

from .audio_analysis import (
    AudioProcessingError,
    AudioWorkerInputError,
    _create_classifier,
    extract_log_mel,
    predict_audio,
    train_machine_model,
)
from .admin_forms import AdminUserForm
from .forms import (
    MachineAudioAnalysisForm,
    MachineAudioSampleForm,
    MachineProfileForm,
    ProfileUpdateForm,
    RegistrationForm,
    SocialSignupForm,
)
from .models import (
    MachineAudioAnalysis,
    MachineAudioModel,
    MachineAudioSample,
    MachineAudioTrainingJob,
    MachineProfile,
    MachineProfileRating,
    UserProfile,
)
from .report_generation import build_machine_analysis_pdf
from .storage import (
    audio_upload_storage,
    image_upload_storage,
    trained_model_upload_storage,
)


class StorageWithoutPath(FileSystemStorage):
    def _open(self, name, mode="rb"):
        return FileSystemStorage(location=self.location)._open(name, mode)

    def path(self, name):
        raise NotImplementedError("Remote storage has no local path.")


class AdminUserFormTests(TestCase):

    def valid_data(self, **overrides):
        data = {
            "first_name": "Avery",
            "last_name": "Taylor",
            "email": "avery@example.com",
            "phone": "+14155552671",
            "company": "Example Company",
            "role": "Machine Operator",
            "password": "Str0ng!UserPass-482",
            "is_active": "on",
        }
        data.update(overrides)
        return data

    def test_rejects_invalid_international_phone(self):
        form = AdminUserForm(
            data=self.valid_data(phone="not-a-phone")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("phone", form.errors)

    def test_rejects_email_used_as_company_name(self):
        form = AdminUserForm(
            data=self.valid_data(company="avery@example.com")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("company", form.errors)

    def test_rejects_password_that_fails_project_policy(self):
        form = AdminUserForm(
            data=self.valid_data(password="password")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("password", form.errors)

    def test_accepts_valid_phone_and_password(self):
        form = AdminUserForm(data=self.valid_data())

        self.assertTrue(form.is_valid(), form.errors)

    def test_validates_names_and_accepts_unicode_letters(self):
        invalid_form = AdminUserForm(
            data=self.valid_data(last_name="Taylor2")
        )
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("last_name", invalid_form.errors)
        self.assertIn("Use letters", str(invalid_form.errors["last_name"]))

        valid_form = AdminUserForm(
            data=self.valid_data(first_name="Zoë", last_name="O’Connor")
        )
        self.assertTrue(valid_form.is_valid(), valid_form.errors)


class AdminBootstrapCommandTests(TestCase):

    def test_creates_superuser_and_does_not_reset_existing_password(self):
        credentials = {
            "DJANGO_BOOTSTRAP_ADMIN_EMAIL": "bootstrap-admin@example.com",
            "DJANGO_BOOTSTRAP_ADMIN_PASSWORD": "Strong!Bootstrap-Password-7392",
        }
        with patch.dict(os.environ, credentials):
            call_command("bootstrap_admin")
            user = User.objects.get(username=credentials["DJANGO_BOOTSTRAP_ADMIN_EMAIL"])
            self.assertTrue(user.is_staff)
            self.assertTrue(user.is_superuser)
            self.assertTrue(user.check_password(credentials["DJANGO_BOOTSTRAP_ADMIN_PASSWORD"]))

            user.set_password("A different valid password! 9372")
            user.save(update_fields=["password"])
            call_command("bootstrap_admin")

        user.refresh_from_db()
        self.assertTrue(user.check_password("A different valid password! 9372"))

    def test_does_not_promote_an_existing_regular_account(self):
        email = "regular-account@example.com"
        User.objects.create_user(
            username=email,
            email=email,
            password="NotTheSamePass-481!",
        )
        credentials = {
            "DJANGO_BOOTSTRAP_ADMIN_EMAIL": email,
            "DJANGO_BOOTSTRAP_ADMIN_PASSWORD": "Strong!Bootstrap-Password-7392",
        }

        with patch.dict(os.environ, credentials):
            with self.assertRaises(CommandError):
                call_command("bootstrap_admin")

        user = User.objects.get(username=email)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)


class MachineReportAndVerificationTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="report-admin@example.com",
            email="report-admin@example.com",
            password="NotTheSamePass-491!",
        )
        self.technician = User.objects.create_user(
            username="report-tech@example.com",
            email="report-tech@example.com",
            password="NotTheSamePass-492!",
            first_name="Morgan",
            last_name="Lee",
        )
        self.technician_profile = UserProfile.objects.create(
            user=self.technician,
            phone="+14155552672",
            company="Report Company",
            role="Maintenance Technician",
        )
        self.operator = User.objects.create_user(
            username="report-operator@example.com",
            email="report-operator@example.com",
            password="NotTheSamePass-493!",
            first_name="Riley",
            last_name="Stone",
        )
        UserProfile.objects.create(
            user=self.operator,
            phone="+14155552673",
            company="Operator Company",
            role="Machine Operator",
        )
        self.other_operator = User.objects.create_user(
            username="other-operator@example.com",
            email="other-operator@example.com",
            password="NotTheSamePass-494!",
        )
        UserProfile.objects.create(
            user=self.other_operator,
            phone="+14155552674",
            company="Other Company",
            role="Machine Operator",
        )
        self.machine = MachineProfile.objects.create(
            user=self.technician,
            name="Press Machine",
            description="A hydraulic press used for report tests.",
        )
        self.model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/report-model.keras",
            version=2,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=6,
        )
        self.analysis = MachineAudioAnalysis.objects.create(
            machine=self.machine,
            user=self.operator,
            model=self.model,
            audio="machine_audio/tests/report-test.wav",
            prediction="abnormal",
            normal_score=0.18,
            abnormal_score=0.82,
        )

    def test_admin_can_verify_only_selected_technicians(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk, self.operator.pk],
            "bulk_action": "verify_technicians",
            "role": "Maintenance Technician",
        })

        self.assertEqual(response.status_code, 302)
        self.technician_profile.refresh_from_db()
        self.assertTrue(self.technician_profile.is_verified)
        self.assertFalse(self.operator.userprofile.is_verified)

        dashboard = self.client.get(reverse("admin_users"), {
            "role": "Maintenance Technician",
        })
        self.assertContains(
            dashboard,
            'class="admin-verified-badge"',
        )

    def test_verification_never_deletes_selected_technician_data(self):
        machine = MachineProfile.objects.create(
            user=self.technician,
            name="Technician verification machine",
            description="Must remain after verification.",
        )
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk],
            "bulk_action": "verify_technicians",
            "role": "Maintenance Technician",
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.technician.pk).exists())
        self.assertTrue(MachineProfile.objects.filter(pk=machine.pk).exists())
        self.technician_profile.refresh_from_db()
        self.assertTrue(self.technician_profile.is_verified)

    def test_remove_verification_only_clears_the_verification_flag(self):
        self.technician_profile.is_verified = True
        self.technician_profile.save(update_fields=["is_verified"])
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk],
            "bulk_action": "unverify_technicians",
        })

        self.assertEqual(response.status_code, 302)
        self.technician_profile.refresh_from_db()
        self.assertFalse(self.technician_profile.is_verified)
        self.assertTrue(User.objects.filter(pk=self.technician.pk).exists())

    def test_missing_bulk_action_never_defaults_to_delete(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk],
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.technician.pk).exists())

    def test_hidden_action_fallback_verifies_selected_technician(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk],
            "requested_action": "verify_technicians",
        })

        self.assertEqual(response.status_code, 302)
        self.technician_profile.refresh_from_db()
        self.assertTrue(self.technician_profile.is_verified)

    def test_operator_cannot_verify_a_technician(self):
        self.client.force_login(self.operator)
        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.technician.pk],
            "bulk_action": "verify_technicians",
        })

        self.assertEqual(response.status_code, 302)
        self.technician_profile.refresh_from_db()
        self.assertFalse(self.technician_profile.is_verified)

    def test_verified_technician_badge_is_visible_on_profile_pages(self):
        self.technician_profile.is_verified = True
        self.technician_profile.save(update_fields=["is_verified"])
        self.client.force_login(self.operator)

        profiles_response = self.client.get(reverse("machine_profiles"))
        detail_response = self.client.get(reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        ))

        self.assertContains(profiles_response, 'class="verified-tick"')
        self.assertContains(
            profiles_response,
            'aria-label="Verified maintenance technician"',
        )
        self.assertNotContains(profiles_response, "✓ Verified")
        self.assertContains(detail_response, "Verified")

    def test_owner_can_preview_and_download_only_their_own_report(self):
        self.client.force_login(self.operator)
        preview = self.client.get(reverse(
            "machine_analysis_report",
            kwargs={"analysis_id": self.analysis.pk},
        ))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Press Machine")
        self.assertContains(preview, "82%")
        self.assertContains(preview, "Report Company")
        self.assertContains(preview, "AITDETMAPROS")
        self.assertNotContains(preview, "Print Preview")

        with patch(
            "aitdetmaprosapp.views.build_machine_analysis_pdf",
            wraps=build_machine_analysis_pdf,
        ) as pdf_builder:
            download = self.client.get(reverse(
                "download_machine_analysis_report",
                kwargs={"analysis_id": self.analysis.pk},
            ))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")
        self.assertIn("attachment;", download["Content-Disposition"])
        pdf_content = b"".join(download.streaming_content)
        self.assertTrue(pdf_content.startswith(b"%PDF-"))
        self.assertIn(b"/Count 1 /Kids", pdf_content)
        self.assertIn(b"/Title (AITDETMAPROS", pdf_content)
        tester_details = pdf_builder.call_args.args[3]
        self.assertEqual(tester_details["Name"], "Riley Stone")
        self.assertNotIn("Username", tester_details)
        self.assertEqual(tester_details["Email"], self.operator.email)
        self.assertEqual(tester_details["Role"], "Machine Operator")
        self.assertEqual(tester_details["Company"], "Operator Company")
        self.assertEqual(tester_details["Phone"], "+14155552673")

    def test_other_operator_cannot_access_an_analysis_report(self):
        self.client.force_login(self.other_operator)
        response = self.client.get(reverse(
            "machine_analysis_report",
            kwargs={"analysis_id": self.analysis.pk},
        ))

        self.assertEqual(response.status_code, 404)


class LoginNavigationTests(TestCase):

    def test_login_page_links_to_the_admin_login_portal(self):
        response = self.client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("admin_login")}"',
        )
        self.assertContains(response, "Admin Login")
        self.assertEqual(
            self.client.get(reverse("admin_login")).status_code,
            200,
        )


class RegistrationFormTests(TestCase):

    @override_settings(
        GOOGLE_OAUTH_ENABLED=True,
        SOCIALACCOUNT_PROVIDERS={
            "google": {
                "APPS": [
                    {
                        "client_id": "google-test-client",
                        "secret": "google-test-secret",
                        "key": "",
                    }
                ],
                "SCOPE": ["profile", "email"],
                "EMAIL_AUTHENTICATION": True,
            }
        },
    )
    def test_google_register_link_starts_a_signup_flow(self):
        response = self.client.get(reverse("register"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "process=signup")

    def test_rejects_email_used_as_another_users_username(self):
        User.objects.create_user(
            username="taken@example.com",
            email="different@example.com",
            password="NotTheSamePass-483!",
        )

        form = RegistrationForm(data={
            "first_name": "Avery",
            "last_name": "Taylor",
            "email": "taken@example.com",
            "phone": "+14155552671",
            "company": "Example Company",
            "role": "Machine Operator",
            "password": "Str0ng!UserPass-482",
            "confirm_password": "Str0ng!UserPass-482",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_rejects_email_as_company_name(self):
        form = RegistrationForm(data={
            "first_name": "Avery",
            "last_name": "Taylor",
            "email": "avery@example.com",
            "phone": "+14155552671",
            "company": "company@example.com",
            "role": "Machine Operator",
            "password": "Str0ng!UserPass-482",
            "confirm_password": "Str0ng!UserPass-482",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("company", form.errors)

    def test_rejects_password_similar_to_registered_name(self):
        form = RegistrationForm(data={
            "first_name": "Avery",
            "last_name": "Taylor",
            "email": "avery@example.com",
            "phone": "+14155552671",
            "company": "Example Company",
            "role": "Machine Operator",
            "password": "Avery123!",
            "confirm_password": "Avery123!",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("password", form.errors)

    def test_name_validation_rejects_digits_and_accepts_unicode_names(self):
        data = {
            "first_name": "Avery",
            "last_name": "Taylor2",
            "email": "names@example.com",
            "phone": "+14155552671",
            "company": "Example Company",
            "role": "Machine Operator",
            "password": "Str0ng!UserPass-482",
            "confirm_password": "Str0ng!UserPass-482",
        }
        invalid_form = RegistrationForm(data=data)
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("last_name", invalid_form.errors)

        data.update(first_name="Zoë", last_name="O’Connor")
        valid_form = RegistrationForm(data=data)
        self.assertTrue(valid_form.is_valid(), valid_form.errors)

    def test_registration_page_displays_name_validation_error(self):
        response = self.client.post(reverse("register"), {
            "first_name": "Avery",
            "last_name": "Taylor2",
            "email": "names@example.com",
            "phone": "+14155552671",
            "company": "Example Company",
            "role": "Machine Operator",
            "password": "Str0ng!UserPass-482",
            "confirm_password": "Str0ng!UserPass-482",
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a valid last name.")
        self.assertContains(response, "Use letters, spaces")


class EnvironmentBooleanTests(SimpleTestCase):

    def test_rejects_invalid_boolean_environment_value(self):
        from aitdetmapros.settings import env_bool
        from django.core.exceptions import ImproperlyConfigured

        with patch.dict("os.environ", {"TEST_BOOLEAN": "tru"}):
            with self.assertRaises(ImproperlyConfigured):
                env_bool("TEST_BOOLEAN")

    def test_accepts_explicit_false_boolean_environment_value(self):
        from aitdetmapros.settings import env_bool

        with patch.dict("os.environ", {"TEST_BOOLEAN": "off"}):
            self.assertFalse(env_bool("TEST_BOOLEAN"))


class ImageStorageConfigurationTests(SimpleTestCase):

    def test_local_storage_is_used_without_cloudinary(self):
        with override_settings(CLOUDINARY_IMAGES_ENABLED=False):
            self.assertIsInstance(image_upload_storage(), FileSystemStorage)

    def test_cloudinary_storage_is_used_when_configured(self):
        from cloudinary_storage.storage import MediaCloudinaryStorage

        with override_settings(CLOUDINARY_IMAGES_ENABLED=True):
            self.assertIsInstance(image_upload_storage(), MediaCloudinaryStorage)

    def test_audio_and_model_files_use_local_storage_without_cloudinary(self):
        with override_settings(CLOUDINARY_IMAGES_ENABLED=False):
            self.assertIsInstance(audio_upload_storage(), FileSystemStorage)
            self.assertIsInstance(trained_model_upload_storage(), FileSystemStorage)

    def test_audio_and_model_files_use_cloudinary_resource_types(self):
        from cloudinary_storage.storage import (
            RawMediaCloudinaryStorage,
            VideoMediaCloudinaryStorage,
        )

        with override_settings(CLOUDINARY_IMAGES_ENABLED=True):
            self.assertIsInstance(
                audio_upload_storage(),
                VideoMediaCloudinaryStorage,
            )
            self.assertIsInstance(
                trained_model_upload_storage(),
                RawMediaCloudinaryStorage,
            )


class SocialSignupFormTests(TestCase):

    def test_google_signup_validates_and_displays_name_errors(self):
        from allauth.socialaccount.models import SocialAccount, SocialLogin
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.template.loader import render_to_string
        from django.test import RequestFactory

        social_login = SocialLogin(
            account=SocialAccount(
                provider="google",
                uid="google-name-validation-user",
            ),
            user=User(
                first_name="Avery",
                last_name="Taylor",
                email="names.google@example.com",
            ),
        )
        form = SocialSignupForm(
            data={
                "first_name": "Avery",
                "last_name": "Taylor2",
                "phone": "+14155552671",
                "role": "Maintenance Technician",
                "company": "Example Company",
                "password1": "Val!d-password-7842",
                "password2": "Val!d-password-7842",
            },
            sociallogin=social_login,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("last_name", form.errors)
        request = RequestFactory().post("/accounts/google/signup/")
        SessionMiddleware(lambda current_request: None).process_request(request)
        request.session.save()
        html = render_to_string(
            "socialaccount/signup.html",
            {"form": form, "messages": []},
            request=request,
        )
        self.assertIn("Last name", html)
        self.assertIn("Enter a valid last name.", html)

    def test_re_registering_existing_google_account_redirects_to_login(self):
        from allauth.core.exceptions import ImmediateHttpResponse
        from allauth.socialaccount.models import SocialAccount, SocialLogin
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.test import RequestFactory

        from .social_adapters import GoogleSocialAccountAdapter

        user = User.objects.create_user(
            username="google-existing@example.com",
            email="google-existing@example.com",
            password="Secure-account-password-481!",
        )
        account = SocialAccount.objects.create(
            user=user,
            provider="google",
            uid="google-existing-user",
        )
        sociallogin = SocialLogin(account=account, user=user)
        sociallogin.state = {"process": "signup"}

        request = RequestFactory().get("/accounts/google/login/callback/")
        SessionMiddleware(lambda current_request: None).process_request(request)
        request.session.save()
        request._messages = FallbackStorage(request)

        with self.assertRaises(ImmediateHttpResponse) as raised:
            GoogleSocialAccountAdapter().pre_social_login(request, sociallogin)

        self.assertEqual(raised.exception.response.url, reverse("login"))
        self.assertIn(
            "already registered",
            str(list(request._messages)[0]).lower(),
        )

    def test_google_authentication_error_uses_the_branded_page(self):
        response = self.client.get(reverse("socialaccount_login_error"))

        self.assertEqual(response.status_code, 401)
        self.assertContains(
            response,
            "Google sign-in couldn’t be completed",
            status_code=401,
        )
        self.assertContains(
            response,
            "css/theme.css?v=4",
            status_code=401,
        )

    def test_google_signup_creates_profile_and_sets_password(self):
        from allauth.socialaccount.models import SocialAccount, SocialLogin
        from allauth.account.adapter import get_adapter
        from django.conf import settings
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.template.loader import render_to_string
        from django.test import RequestFactory

        social_user = User(
            first_name="Avery",
            last_name="Taylor",
            email="avery.google@example.com",
        )
        social_login = SocialLogin(
            account=SocialAccount(
                provider="google",
                uid="google-test-user",
            ),
            user=social_user,
        )
        self.assertEqual(
            settings.SOCIALACCOUNT_FORMS["signup"],
            "aitdetmaprosapp.forms.SocialSignupForm",
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                form = SocialSignupForm(
                    data={
                        "first_name": "Avery",
                        "last_name": "Taylor",
                        "phone": "+14155552671",
                        "role": "Maintenance Technician",
                        "company": "Example Company",
                        "password1": "Val!d-password-7842",
                        "password2": "Val!d-password-7842",
                    },
                    sociallogin=social_login,
                )
                self.assertTrue(form.is_valid(), form.errors)

                request = RequestFactory().post("/accounts/google/signup/")
                SessionMiddleware(lambda current_request: None).process_request(
                    request
                )
                request.session.save()
                signup_html = render_to_string(
                    "socialaccount/signup.html",
                    {"form": form, "messages": []},
                    request=request,
                )
                self.assertIn("First name", signup_html)
                self.assertNotIn("Profile picture", signup_html)
                self.assertIn("Confirm password", signup_html)
                self.assertIn('data-target="id_password1"', signup_html)
                self.assertIn('id="password-match"', signup_html)
                self.assertEqual(
                    get_adapter().get_signup_redirect_url(request),
                    reverse("index"),
                )
                user = form.save(request)
                profile = UserProfile.objects.get(user=user)

                self.assertTrue(
                    SocialAccount.objects.filter(
                        provider="google",
                        uid="google-test-user",
                        user=user,
                    ).exists()
                )
                self.assertEqual(user.email, "avery.google@example.com")
                self.assertEqual(user.first_name, "Avery")
                self.assertEqual(user.last_name, "Taylor")
                self.assertTrue(user.check_password("Val!d-password-7842"))
                self.assertEqual(profile.phone, "+14155552671")
                self.assertEqual(profile.company, "Example Company")
                self.assertEqual(profile.role, "Maintenance Technician")
                self.assertFalse(profile.profile_picture)
                login_response = self.client.post(reverse("login"), {
                    "email": user.email,
                    "password": "Val!d-password-7842",
                })
                self.assertRedirects(login_response, reverse("index"))


class AccountDeletionTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="delete-account@example.com",
            email="delete-account@example.com",
            password="Secure-account-password-481!",
        )
        UserProfile.objects.create(
            user=self.user,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )
        self.client.force_login(self.user)
        self.url = reverse("delete_account")

    def test_deletion_requires_confirmation_and_correct_matching_passwords(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Delete your")

        response = self.client.post(self.url, {
            "stage": "confirm",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

        response = self.client.post(self.url, {
            "stage": "confirm",
            "confirm_deletion": "yes",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Confirm your")

        response = self.client.post(self.url, {
            "stage": "password",
            "password": "wrong-password",
            "confirm_password": "wrong-password",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

        response = self.client.post(self.url, {
            "stage": "password",
            "password": "Secure-account-password-481!",
            "confirm_password": "different-password",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

        response = self.client.post(self.url, {
            "stage": "password",
            "password": "Secure-account-password-481!",
            "confirm_password": "Secure-account-password-481!",
        })
        self.assertRedirects(response, reverse("index"))
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())

    def test_google_only_account_can_set_password_before_deletion(self):
        user = User.objects.create_user(
            username="google-only@example.com",
            email="google-only@example.com",
            password=None,
        )
        UserProfile.objects.create(
            user=user,
            phone="+14155552672",
            company="Example Company",
            role="Machine Operator",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("profile"))
        self.assertContains(response, "Set Password")

        response = self.client.post(reverse("profile"), {
            "form_type": "password",
            "new_password1": "New-account-password-482!",
            "new_password2": "New-account-password-482!",
        })
        self.assertRedirects(response, reverse("profile"))

        user.refresh_from_db()
        self.assertTrue(user.check_password("New-account-password-482!"))


class ProfileUpdateFormTests(TestCase):

    def test_email_company_is_hidden_and_must_be_replaced(self):
        user = User.objects.create_user(
            username="company-owner@example.com",
            email="company-owner@example.com",
            password="NotTheSamePass-481!",
            first_name="Avery",
            last_name="Taylor",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552671",
            company=user.email,
            role="Maintenance Technician",
        )

        form = ProfileUpdateForm(user=user, profile=profile)
        self.assertEqual(form["company"].value(), "")

        form = ProfileUpdateForm(
            data={
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email": user.email,
                "phone": profile.phone,
                "company": user.email,
                "role": profile.role,
            },
            user=user,
            profile=profile,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("company", form.errors)

    def test_profile_update_rejects_invalid_name_with_field_error(self):
        user = User.objects.create_user(
            username="name-validation@example.com",
            email="name-validation@example.com",
            password="NotTheSamePass-481!",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )
        form = ProfileUpdateForm(
            data={
                "first_name": "Avery",
                "last_name": "Taylor2",
                "email": user.email,
                "phone": "+14155552671",
                "company": "Example Company",
                "role": "Machine Operator",
            },
            user=user,
            profile=profile,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("last_name", form.errors)
        self.assertIn("Use letters", str(form.errors["last_name"]))

    def test_profile_picture_is_served_in_production_for_its_owner_only(self):
        user = User.objects.create_user(
            username="picture-owner@example.com",
            email="picture-owner@example.com",
            password="NotTheSamePass-481!",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )
        other_user = User.objects.create_user(
            username="other-picture-user@example.com",
            email="other-picture-user@example.com",
            password="NotTheSamePass-482!",
        )
        image_buffer = BytesIO()
        Image.new("RGB", (2, 2), color="red").save(
            image_buffer,
            format="PNG",
        )
        image = SimpleUploadedFile(
            "profile.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

        self.client.force_login(user)
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, DEBUG=False):
                response = self.client.post(reverse("profile"), {
                    "form_type": "profile",
                    "first_name": "Avery",
                    "last_name": "Taylor",
                    "email": user.email,
                    "phone": "+14155552671",
                    "company": "Example Company",
                    "role": "Machine Operator",
                    "profile_picture": image,
                })

                self.assertRedirects(response, reverse("profile"))
                profile.refresh_from_db()
                picture_response = self.client.get(
                    profile.profile_picture.url,
                )
                self.assertEqual(picture_response.status_code, 200)
                self.assertEqual(picture_response["Content-Type"], "image/png")
                picture_bytes = b"".join(picture_response.streaming_content)
                picture_response.close()
                self.assertTrue(picture_bytes.startswith(b"\x89PNG"))

                self.client.force_login(other_user)
                denied_response = self.client.get(profile.profile_picture.url)
                self.assertEqual(denied_response.status_code, 404)

    def test_users_cannot_change_their_own_machine_role(self):
        user = User.objects.create_user(
            username="operator@example.com",
            email="operator@example.com",
            password="NotTheSamePass-482!",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552670",
            company="Example Company",
            role="Machine Operator",
        )

        form = ProfileUpdateForm(
            data={
                "first_name": "Avery",
                "last_name": "Taylor",
                "email": user.email,
                "phone": "+14155552670",
                "company": "Example Company",
                "role": "Maintenance Technician",
            },
            user=user,
            profile=profile,
        )

        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        profile.refresh_from_db()
        self.assertEqual(profile.role, "Machine Operator")

    def test_rejects_email_used_as_another_users_username(self):
        user = User.objects.create_user(
            username="current@example.com",
            email="current@example.com",
            password="NotTheSamePass-483!",
        )
        other_user = User.objects.create_user(
            username="taken@example.com",
            email="different@example.com",
            password="NotTheSamePass-484!",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )

        form = ProfileUpdateForm(
            data={
                "first_name": "Avery",
                "last_name": "Taylor",
                "email": other_user.username,
                "phone": "+14155552671",
                "company": "Example Company",
                "role": "Machine Operator",
            },
            user=user,
            profile=profile,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_profile_update_rolls_back_without_deleting_old_picture(self):
        user = User.objects.create_user(
            username="picture@example.com",
            email="picture@example.com",
            password="NotTheSamePass-485!",
        )
        profile = UserProfile.objects.create(
            user=user,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                profile.profile_picture.save(
                    "old-picture.png",
                    ContentFile(b"old picture"),
                    save=True,
                )
                old_picture_name = profile.profile_picture.name

                form = ProfileUpdateForm(
                    data={
                        "first_name": "Avery",
                        "last_name": "Taylor",
                        "email": user.email,
                        "phone": "+14155552671",
                        "company": "Example Company",
                        "role": "Machine Operator",
                        "remove_profile_picture": "on",
                    },
                    user=user,
                    profile=profile,
                )
                self.assertTrue(form.is_valid(), form.errors)

                with patch.object(
                    profile,
                    "save",
                    side_effect=DatabaseError("profile save failed"),
                ):
                    with self.assertRaises(DatabaseError):
                        form.save()

                user.refresh_from_db()
                profile.refresh_from_db()
                self.assertEqual(user.first_name, "")
                self.assertEqual(profile.profile_picture.name, old_picture_name)
                self.assertTrue(
                    profile.profile_picture.storage.exists(old_picture_name)
                )


class AdminDashboardTests(TestCase):

    def test_role_totals_exclude_superusers(self):
        admin = User.objects.create_superuser(
            username="admin@example.com",
            email="admin@example.com",
            password="NotTheSamePass-483!",
        )
        regular_user = User.objects.create_user(
            username="member@example.com",
            email="member@example.com",
            password="NotTheSamePass-484!",
        )
        UserProfile.objects.create(
            user=admin,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )
        UserProfile.objects.create(
            user=regular_user,
            phone="+14155552672",
            company="Example Company",
            role="Machine Operator",
        )
        self.client.force_login(admin)

        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_users"], 1)
        self.assertEqual(response.context["total_operators"], 1)


class AdminMachineManagementTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="machine-admin@example.com",
            email="machine-admin@example.com",
            password="NotTheSamePass-491!",
        )
        self.owner = User.objects.create_user(
            username="managed-owner@example.com",
            email="managed-owner@example.com",
            password="NotTheSamePass-492!",
        )
        self.contributor = User.objects.create_user(
            username="managed-contributor@example.com",
            email="managed-contributor@example.com",
            password="NotTheSamePass-493!",
        )
        UserProfile.objects.create(
            user=self.owner,
            phone="+14155552670",
            company="Example Company",
            role="Maintenance Technician",
        )
        UserProfile.objects.create(
            user=self.contributor,
            phone="+14155552671",
            company="Example Company",
            role="Machine Operator",
        )

    def test_machine_profile_pages_require_admin_access(self):
        list_url = reverse("admin_machine_profiles")
        response = self.client.get(list_url)
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.owner)
        response = self.client.get(list_url)
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.admin)
        response = self.client.get(list_url)
        self.assertEqual(response.status_code, 200)

    def test_admin_can_filter_profiles_by_creator_and_view_all_details(self):
        self.owner.first_name = "Casey"
        self.owner.last_name = "Morgan"
        self.owner.save(update_fields=["first_name", "last_name"])
        self.owner.userprofile.is_verified = True
        self.owner.userprofile.save(update_fields=["is_verified"])
        machine = MachineProfile.objects.create(
            user=self.owner,
            name="Admin inspected press",
            description="A profile visible to the administrator.",
        )
        MachineProfile.objects.create(
            user=self.contributor,
            name="Unfiltered machine",
            description="Owned by another user.",
        )
        sample = MachineAudioSample.objects.create(
            machine=machine,
            user=self.contributor,
            label=MachineAudioSample.Label.NORMAL,
            audio="machine_audio/references/sample.wav",
        )
        model = MachineAudioModel.objects.create(
            machine=machine,
            model_file="machine_audio/models/press.keras",
            version=3,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=6,
        )
        analysis = MachineAudioAnalysis.objects.create(
            machine=machine,
            user=self.contributor,
            model=model,
            audio="machine_audio/tests/test.wav",
            prediction=MachineAudioAnalysis.Prediction.ABNORMAL,
            normal_score=0.2,
            abnormal_score=0.8,
        )
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("admin_machine_profiles"),
            {"user": self.owner.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, machine.name)
        self.assertContains(response, "Example Company")
        self.assertContains(response, "Casey Morgan")
        self.assertContains(response, 'class="admin-verified-badge"')
        self.assertNotContains(response, "Unfiltered machine")

        response = self.client.get(reverse(
            "admin_machine_profile_detail",
            kwargs={"machine_id": machine.pk},
        ))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, machine.description)
        self.assertContains(response, "Example Company")
        self.assertContains(response, 'class="admin-verified-badge"')
        self.assertContains(response, self.owner.email)
        self.assertContains(response, self.contributor.email)
        self.assertContains(response, "v3")
        self.assertContains(response, "80%")
        self.assertEqual(list(response.context["samples"]), [sample])
        self.assertEqual(list(response.context["analyses"]), [analysis])

    def test_admin_can_filter_machine_profiles_by_company_and_technician(self):
        matching = MachineProfile.objects.create(
            user=self.owner,
            name="Company machine",
            description="Owned by the selected technician.",
        )
        other_owner = User.objects.create_user(
            username="other-tech@example.com",
            email="other-tech@example.com",
            password="NotTheSamePass-494!",
        )
        UserProfile.objects.create(
            user=other_owner,
            phone="+14155552672",
            company="Other Company",
            role="Maintenance Technician",
        )
        MachineProfile.objects.create(
            user=other_owner,
            name="Other company machine",
            description="Not in the selected company.",
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("admin_machine_profiles"), {
            "technician": self.owner.pk,
            "company": "Example Company",
            "sort": "name",
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, matching.name)
        self.assertNotContains(response, "Other company machine")
        self.assertEqual(response.context["selected_sort"], "name")

    def test_admin_company_filter_omits_email_values(self):
        profile = self.owner.userprofile
        profile.company = self.owner.email
        profile.save(update_fields=["company"])
        MachineProfile.objects.create(
            user=self.owner,
            name="Email company profile",
            description="Company was incorrectly set to an email address.",
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("admin_machine_profiles"))

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.owner.email, response.context["companies"])
        self.assertContains(response, "Not provided")

    def test_bulk_machine_profile_delete_keeps_technician_account(self):
        machine = MachineProfile.objects.create(
            user=self.owner,
            name="Bulk delete profile",
            description="The technician account must remain.",
        )
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_machine_profiles"), {
            "machine_ids": [machine.pk],
        })

        self.assertRedirects(response, reverse("admin_machine_profiles"))
        self.assertFalse(MachineProfile.objects.filter(pk=machine.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.assertTrue(UserProfile.objects.filter(user=self.owner).exists())

    def test_bulk_technician_delete_removes_owned_profiles_and_account(self):
        machine = MachineProfile.objects.create(
            user=self.owner,
            name="Technician-owned profile",
            description="Removed when its technician account is deleted.",
        )
        self.client.force_login(self.admin)

        response = self.client.post(reverse("admin_users"), {
            "user_ids": [self.owner.pk],
            "bulk_action": "delete_users",
            "role": "Maintenance Technician",
        })

        self.assertRedirects(
            response,
            f"{reverse('admin_users')}?role=Maintenance+Technician",
        )
        self.assertFalse(User.objects.filter(pk=self.owner.pk).exists())
        self.assertFalse(MachineProfile.objects.filter(pk=machine.pk).exists())

    def test_admin_global_delete_removes_profile_and_related_records(self):
        machine = MachineProfile.objects.create(
            user=self.owner,
            name="Globally deletable machine",
            description="Delete all related resources.",
        )
        delete_url = reverse(
            "admin_delete_machine_profile",
            kwargs={"machine_id": machine.pk},
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image_buffer = BytesIO()
                Image.new("RGB", (1, 1), color="purple").save(
                    image_buffer,
                    format="PNG",
                )
                machine.image.save(
                    "global-machine.png",
                    ContentFile(image_buffer.getvalue()),
                    save=True,
                )
                sample = MachineAudioSample(
                    machine=machine,
                    user=self.contributor,
                    label=MachineAudioSample.Label.NORMAL,
                )
                sample.audio.save(
                    "global-reference.wav",
                    ContentFile(b"shared recording"),
                    save=True,
                )
                model = MachineAudioModel.objects.create(
                    machine=machine,
                    model_file="",
                    version=1,
                    audio_revision=0,
                    normal_sample_count=5,
                    abnormal_sample_count=5,
                )
                model.model_file.save(
                    "global-model.keras",
                    ContentFile(b"model data"),
                    save=True,
                )
                analysis = MachineAudioAnalysis(
                    machine=machine,
                    user=self.contributor,
                    model=model,
                    prediction=MachineAudioAnalysis.Prediction.NORMAL,
                    normal_score=0.9,
                    abnormal_score=0.1,
                )
                analysis.audio.save(
                    "global-analysis.wav",
                    ContentFile(b"private test recording"),
                    save=True,
                )
                stored_files = [
                    machine.image,
                    sample.audio,
                    model.model_file,
                    analysis.audio,
                ]
                file_locations = [
                    (stored_file.storage, stored_file.name)
                    for stored_file in stored_files
                ]

                audio_url = reverse(
                    "admin_machine_analysis_audio",
                    kwargs={"analysis_id": analysis.pk},
                )
                self.client.force_login(self.owner)
                response = self.client.get(audio_url)
                self.assertEqual(response.status_code, 302)

                self.client.force_login(self.admin)
                response = self.client.get(audio_url)
                self.assertEqual(response.status_code, 200)
                response.close()

                response = self.client.get(delete_url)
                self.assertEqual(response.status_code, 200)
                response = self.client.post(delete_url)

                self.assertRedirects(response, reverse("admin_machine_profiles"))
                self.assertFalse(MachineProfile.objects.filter(pk=machine.pk).exists())
                self.assertFalse(MachineAudioSample.objects.filter(pk=sample.pk).exists())
                self.assertFalse(MachineAudioModel.objects.filter(pk=model.pk).exists())
                self.assertFalse(MachineAudioAnalysis.objects.filter(pk=analysis.pk).exists())
                for storage, name in file_locations:
                    self.assertFalse(storage.exists(name))

    def test_admin_user_delete_cleans_contributed_audio_and_stales_shared_model(self):
        machine = MachineProfile.objects.create(
            user=self.owner,
            name="Shared training machine",
            description="A contributor's deletion changes its training data.",
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                sample = MachineAudioSample(
                    machine=machine,
                    user=self.contributor,
                    label=MachineAudioSample.Label.NORMAL,
                )
                sample.audio.save(
                    "contributed.wav",
                    ContentFile(b"reference recording"),
                    save=True,
                )
                model = MachineAudioModel.objects.create(
                    machine=machine,
                    model_file="machine_audio/models/shared.keras",
                    version=1,
                    audio_revision=0,
                    normal_sample_count=5,
                    abnormal_sample_count=5,
                )
                analysis = MachineAudioAnalysis(
                    machine=machine,
                    user=self.contributor,
                    model=model,
                    prediction=MachineAudioAnalysis.Prediction.NORMAL,
                    normal_score=0.8,
                    abnormal_score=0.2,
                )
                analysis.audio.save(
                    "private-test.wav",
                    ContentFile(b"private test recording"),
                    save=True,
                )
                sample_storage = sample.audio.storage
                sample_name = sample.audio.name
                analysis_storage = analysis.audio.storage
                analysis_name = analysis.audio.name

                self.client.force_login(self.admin)
                response = self.client.post(reverse(
                    "admin_delete_user",
                    kwargs={"user_id": self.contributor.pk},
                ))

                self.assertRedirects(response, reverse("admin_users"))
                self.assertFalse(User.objects.filter(pk=self.contributor.pk).exists())
                self.assertFalse(MachineAudioSample.objects.filter(pk=sample.pk).exists())
                self.assertFalse(MachineAudioAnalysis.objects.filter(pk=analysis.pk).exists())
                self.assertFalse(sample_storage.exists(sample_name))
                self.assertFalse(analysis_storage.exists(analysis_name))

                machine.refresh_from_db()
                model.refresh_from_db()
                self.assertEqual(machine.audio_revision, 1)
                self.assertNotEqual(model.audio_revision, machine.audio_revision)


class MachineProfileTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="machine-owner@example.com",
            email="machine-owner@example.com",
            password="NotTheSamePass-485!",
        )
        self.other_user = User.objects.create_user(
            username="another-owner@example.com",
            email="another-owner@example.com",
            password="NotTheSamePass-486!",
        )
        UserProfile.objects.create(
            user=self.user,
            phone="+14155552671",
            company="Example Company",
            role="Maintenance Technician",
        )
        UserProfile.objects.create(
            user=self.other_user,
            phone="+14155552672",
            company="Example Company",
            role="Machine Operator",
        )

    def test_machine_profile_form_requires_name_and_description(self):
        form = MachineProfileForm(data={
            "name": " ",
            "description": " ",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)
        self.assertIn("description", form.errors)

    def test_authenticated_user_can_create_and_browse_global_profiles(self):
        own_profile = MachineProfile.objects.create(
            user=self.user,
            name="Press A",
            description="Hydraulic press",
        )
        MachineProfile.objects.create(
            user=self.other_user,
            name="Other machine",
            description="Belongs to another user",
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("machine_profiles"), {
            "name": "CNC Mill",
            "description": "Three-axis milling machine",
        })

        self.assertRedirects(response, reverse("machine_profiles"))
        self.assertTrue(
            MachineProfile.objects.filter(
                user=self.user,
                name="CNC Mill",
                description="Three-axis milling machine",
            ).exists()
        )

        response = self.client.get(reverse("machine_profiles"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own_profile.name)
        self.assertContains(response, "CNC Mill")
        self.assertContains(response, "Other machine")

    def test_operator_can_browse_but_cannot_create_machine_profiles(self):
        self.client.force_login(self.other_user)

        response = self.client.post(reverse("machine_profiles"), {
            "name": "Unauthorized machine",
            "description": "Should not be created",
        })

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            MachineProfile.objects.filter(name="Unauthorized machine").exists()
        )
        response = self.client.get(reverse("machine_profiles"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Add a machine")

    def test_other_technician_sees_test_only_action_in_machine_library(self):
        machine = MachineProfile.objects.create(
            user=self.user,
            name="Technician shared machine",
            description="A shared profile for testing.",
        )
        self.client.force_login(self.user)
        owner_response = self.client.get(reverse("machine_profiles"))
        self.assertContains(owner_response, "Manage profile &amp; test")

        other_technician = User.objects.create_user(
            username="other-library-technician@example.com",
            email="other-library-technician@example.com",
            password="NotTheSamePass-486!",
        )
        UserProfile.objects.create(
            user=other_technician,
            phone="+14155552677",
            company="Example Company",
            role="Maintenance Technician",
        )
        self.client.force_login(other_technician)

        response = self.client.get(reverse("machine_profiles"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test profile")
        self.assertNotContains(response, "Manage profile &amp; test")
        self.assertNotContains(response, "Manage profile & test")
        self.assertContains(response, machine.name)

    def test_machine_library_orders_by_average_stars_and_shows_profile_owner(self):
        top_profile = MachineProfile.objects.create(
            user=self.user,
            name="Top rated press",
            description="Popular machine",
        )
        lower_profile = MachineProfile.objects.create(
            user=self.user,
            name="Lower rated press",
            description="Another machine",
        )
        operator = self.other_user

        for machine, stars in ((top_profile, 5), (lower_profile, 2)):
            model = MachineAudioModel.objects.create(
                machine=machine,
                model_file="",
                version=1,
                audio_revision=0,
                normal_sample_count=5,
                abnormal_sample_count=5,
            )
            analysis = MachineAudioAnalysis.objects.create(
                machine=machine,
                user=operator,
                model=model,
                prediction="normal",
                normal_score=0.9,
                abnormal_score=0.1,
            )
            MachineProfileRating.objects.create(
                machine=machine,
                user=operator,
                analysis=analysis,
                stars=stars,
            )

        self.client.force_login(operator)
        response = self.client.get(reverse("machine_profiles"))

        self.assertEqual(response.status_code, 200)
        ordered_ids = list(
            response.context["machine_profiles"].values_list("pk", flat=True)
        )
        self.assertLess(ordered_ids.index(top_profile.pk), ordered_ids.index(lower_profile.pk))
        self.assertContains(response, "Example Company")
        self.assertContains(response, "5.0")

    def test_machine_library_does_not_display_email_as_company(self):
        self.user.first_name = "Avery"
        self.user.last_name = "Taylor"
        self.user.save(update_fields=["first_name", "last_name"])
        profile = self.user.userprofile
        profile.company = self.user.email
        profile.save(update_fields=["company"])
        machine = MachineProfile.objects.create(
            user=self.user,
            name="Email company press",
            description="Its company field contains an email by mistake.",
        )
        self.client.force_login(self.other_user)

        response = self.client.get(reverse("machine_profiles"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, machine.name)
        self.assertContains(response, "Not provided")
        self.assertNotContains(response, self.user.email)

    def test_machine_detail_shows_company_and_verified_creator_without_email_fallback(self):
        self.user.first_name = "Avery"
        self.user.last_name = "Taylor"
        self.user.save(update_fields=["first_name", "last_name"])
        profile = self.user.userprofile
        profile.company = "Example Manufacturing"
        profile.is_verified = True
        profile.save(update_fields=["company", "is_verified"])
        machine = MachineProfile.objects.create(
            user=self.user,
            name="Verified technician press",
            description="A machine owned by a verified technician.",
        )
        self.client.force_login(self.other_user)
        detail_url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": machine.pk},
        )

        response = self.client.get(detail_url)

        self.assertContains(response, "Created by Avery Taylor")
        self.assertContains(response, "Company: Example Manufacturing")
        self.assertContains(response, 'class="verified-badge"')
        self.assertNotContains(response, self.user.email)

        profile.company = self.user.email
        profile.save(update_fields=["company"])
        response = self.client.get(detail_url)

        self.assertContains(response, "Company: Not provided")
        self.assertNotContains(response, self.user.email)

    def test_machine_profiles_page_requires_login(self):
        response = self.client.get(reverse("machine_profiles"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('machine_profiles')}",
        )

    def test_avatar_profile_menu_is_only_shown_on_homepage(self):
        self.client.force_login(self.user)

        homepage = self.client.get(reverse("index"))
        self.assertEqual(homepage.status_code, 200)
        self.assertContains(homepage, 'class="nav-profile-menu"')
        self.assertContains(homepage, "Edit personal information")
        self.assertContains(homepage, "Delete profile")

        machine_page = self.client.get(reverse("machine_profiles"))
        self.assertEqual(machine_page.status_code, 200)
        self.assertNotContains(machine_page, 'class="nav-profile-menu"')
        self.assertNotContains(machine_page, "Edit profile")
        self.assertNotContains(machine_page, "Delete profile")

    def test_profile_home_link_uses_the_glass_button_style(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("profile"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'class="back-link secondary-button profile-back-link"',
        )

    def test_user_profile_displays_the_saved_role(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("profile"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your Role")
        self.assertContains(response, "Maintenance Technician")

    def test_user_can_upload_machine_image(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="red").save(image_buffer, format="PNG")
        image = SimpleUploadedFile(
            "machine.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )
        self.client.force_login(self.user)

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, DEBUG=False):
                response = self.client.post(reverse("machine_profiles"), {
                    "name": "Image machine",
                    "description": "Machine with a reference image",
                    "image": image,
                })

                self.assertRedirects(response, reverse("machine_profiles"))
                profile = MachineProfile.objects.get(name="Image machine")
                self.assertTrue(profile.image.name.startswith("machine_profiles/"))
                self.assertTrue(profile.image.storage.exists(profile.image.name))
                image_response = self.client.get(profile.image.url)
                self.assertEqual(image_response.status_code, 200)
                self.assertEqual(image_response["Content-Type"], "image/png")
                image_bytes = b"".join(image_response.streaming_content)
                image_response.close()
                self.assertTrue(image_bytes.startswith(b"\x89PNG"))


class MachineAudioWorkflowTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="audio-owner@example.com",
            email="audio-owner@example.com",
            password="NotTheSamePass-487!",
        )
        self.machine = MachineProfile.objects.create(
            user=self.user,
            name="Hydraulic Press",
            description="Reference press used for audio tests",
        )
        UserProfile.objects.create(
            user=self.user,
            phone="+14155552673",
            company="Example Company",
            role="Maintenance Technician",
        )

    def test_training_retries_when_next_model_version_is_already_taken(self):
        from django.db.models.query import QuerySet

        def fake_audio_worker(arguments, progress_callback=None):
            if arguments[0] == "train":
                model_path = Path(arguments[arguments.index("--model") + 1])
                model_path.write_bytes(b"trained model")
            return [{"type": "complete"}]

        MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                for label in ("normal", "abnormal"):
                    for index in range(5):
                        sample = MachineAudioSample(
                            machine=self.machine,
                            user=self.user,
                            label=label,
                        )
                        sample.audio.save(
                            f"{label}-{index}.wav",
                            ContentFile(b"reference audio"),
                            save=True,
                        )

                original_first = QuerySet.first
                first_call = True

                def return_stale_latest(queryset):
                    nonlocal first_call
                    if queryset.model is MachineAudioModel and first_call:
                        first_call = False
                        return None
                    return original_first(queryset)

                with (
                    patch(
                        "aitdetmaprosapp.audio_analysis._run_audio_worker",
                        side_effect=fake_audio_worker,
                    ),
                    patch(
                        "django.db.models.query.QuerySet.first",
                        new=return_stale_latest,
                    ),
                ):
                    trained_model = train_machine_model(self.machine)

        self.assertEqual(trained_model.version, 2)
        self.assertEqual(
            list(
                self.machine.audio_models.order_by("version").values_list(
                    "version",
                    flat=True,
                )
            ),
            [1, 2],
        )

    def test_audio_forms_only_accept_supported_file_extensions(self):
        unsupported_audio = SimpleUploadedFile(
            "recording.exe",
            b"not audio",
            content_type="application/octet-stream",
        )
        form = MachineAudioSampleForm(
            data={"label": "normal"},
            files={"audio": unsupported_audio},
        )

        self.assertFalse(form.is_valid())
        self.assertIn("audio", form.errors)

        analysis_form = MachineAudioAnalysisForm(files={
            "audio": SimpleUploadedFile(
                "recording.exe",
                b"not audio",
                content_type="application/octet-stream",
            ),
        })
        self.assertFalse(analysis_form.is_valid())
        self.assertIn("audio", analysis_form.errors)

    def test_machine_detail_is_global_but_requires_login(self):
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        response = self.client.get(url)
        self.assertRedirects(response, f"{reverse('login')}?next={url}")

        self.client.force_login(self.user)
        other_machine = MachineProfile.objects.create(
            user=User.objects.create_user(
                username="audio-other@example.com",
                email="audio-other@example.com",
                password="NotTheSamePass-488!",
            ),
            name="Other machine",
            description="Private machine",
        )
        response = self.client.get(reverse(
            "machine_profile_detail",
            kwargs={"machine_id": other_machine.pk},
        ))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Other machine")

    def test_operator_can_only_add_rating_after_testing_a_trained_profile(self):
        operator = User.objects.create_user(
            username="machine-operator@example.com",
            email="machine-operator@example.com",
            password="NotTheSamePass-491!",
        )
        UserProfile.objects.create(
            user=operator,
            phone="+14155552674",
            company="Example Company",
            role="Machine Operator",
        )
        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/test-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        self.client.force_login(operator)

        response = self.client.get(url)
        self.assertContains(response, "Test a new sound")
        self.assertNotContains(response, "Add labeled sounds")
        self.assertNotContains(response, "Submit rating")

        response = self.client.post(url, {
            "action": "rate",
            "analysis_id": "99999",
            "stars": "5",
        })
        self.assertEqual(response.status_code, 404)
        self.assertFalse(MachineProfileRating.objects.exists())

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                with patch(
                    "aitdetmaprosapp.views.predict_audio",
                    return_value=("normal", 0.9, 0.1),
                ):
                    response = self.client.post(url, {
                        "action": "analyze",
                        "audio": SimpleUploadedFile(
                            "operator-test.wav",
                            b"test recording",
                            content_type="audio/wav",
                        ),
                    })
                analysis = MachineAudioAnalysis.objects.get(
                    machine=self.machine,
                    user=operator,
                )
                self.assertRedirects(response, f"{url}?analysis={analysis.pk}")

                response = self.client.get(url, {"analysis": analysis.pk})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.content.decode().count('class="machine-rating-choice"'),
                    5,
                )
                self.assertContains(response, "Community Rating")
                self.assertContains(response, "★★★★★")

                response = self.client.post(url, {
                    "action": "rate",
                    "analysis_id": analysis.pk,
                    "stars": "5",
                })

        rating = MachineProfileRating.objects.get(
            machine=self.machine,
            user=operator,
        )
        self.assertEqual(rating.stars, 5)
        self.assertEqual(rating.analysis, analysis)
        self.assertRedirects(response, f"{url}?analysis={analysis.pk}")

        response = self.client.get(url, {"analysis": analysis.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'aria-label="Average community rating: 5.0 out of 5 stars"',
        )
        self.assertContains(response, "1 rating")
        self.assertContains(response, "Your Rating")
        self.assertContains(response, "5/5")
        self.assertNotContains(response, "out of 6 stars")

        response = self.client.get(reverse("machine_profiles"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.machine.name)
        self.assertContains(response, "5.0 / 5")

    def test_technician_can_rate_other_profiles_but_not_their_own(self):
        own_model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        own_analysis = MachineAudioAnalysis.objects.create(
            machine=self.machine,
            user=self.user,
            model=own_model,
            prediction="normal",
            normal_score=0.9,
            abnormal_score=0.1,
        )
        other_owner = User.objects.create_user(
            username="other-technician@example.com",
            email="other-technician@example.com",
            password="NotTheSamePass-492!",
        )
        UserProfile.objects.create(
            user=other_owner,
            phone="+14155552678",
            company="Example Company",
            role="Maintenance Technician",
        )
        other_machine = MachineProfile.objects.create(
            user=other_owner,
            name="Other technician's machine",
            description="A machine managed by another technician.",
        )
        other_model = MachineAudioModel.objects.create(
            machine=other_machine,
            model_file="",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        other_analysis = MachineAudioAnalysis.objects.create(
            machine=other_machine,
            user=self.user,
            model=other_model,
            prediction="normal",
            normal_score=0.9,
            abnormal_score=0.1,
        )
        self.client.force_login(self.user)

        own_url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        response = self.client.get(own_url, {"analysis": own_analysis.pk})
        self.assertNotContains(response, "Submit rating")
        response = self.client.post(own_url, {
            "action": "rate",
            "analysis_id": own_analysis.pk,
            "stars": "5",
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(MachineProfileRating.objects.exists())

        other_url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": other_machine.pk},
        )
        response = self.client.get(other_url, {"analysis": other_analysis.pk})
        self.assertContains(response, "Submit rating")
        self.assertEqual(
            response.content.decode().count('class="machine-rating-choice"'),
            5,
        )
        response = self.client.post(other_url, {
            "action": "rate",
            "analysis_id": other_analysis.pk,
            "stars": "4",
        })

        self.assertRedirects(
            response,
            f"{other_url}?analysis={other_analysis.pk}",
        )
        rating = MachineProfileRating.objects.get(
            machine=other_machine,
            user=self.user,
        )
        self.assertEqual(rating.stars, 4)
        self.assertEqual(rating.analysis, other_analysis)

    def test_operator_cannot_upload_reference_audio_or_train_models(self):
        operator = User.objects.create_user(
            username="restricted-operator@example.com",
            email="restricted-operator@example.com",
            password="NotTheSamePass-492!",
        )
        UserProfile.objects.create(
            user=operator,
            phone="+14155552675",
            company="Example Company",
            role="Machine Operator",
        )
        self.client.force_login(operator)
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )

        response = self.client.post(url, {"action": "train"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(url, {
            "action": "add_sample",
            "label": "normal",
            "audio": SimpleUploadedFile("sound.wav", b"audio"),
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(MachineAudioSample.objects.filter(machine=self.machine).exists())
        self.assertFalse(MachineAudioModel.objects.filter(machine=self.machine).exists())

    def test_other_technician_can_test_but_cannot_manage_profiles(self):
        other_technician = User.objects.create_user(
            username="other-technician@example.com",
            email="other-technician@example.com",
            password="NotTheSamePass-493!",
        )
        UserProfile.objects.create(
            user=other_technician,
            phone="+14155552676",
            company="Example Company",
            role="Maintenance Technician",
        )
        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/shared-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        sample = MachineAudioSample.objects.create(
            machine=self.machine,
            user=self.user,
            label=MachineAudioSample.Label.NORMAL,
            audio="machine_audio/references/owner-reference.wav",
        )
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        self.client.force_login(other_technician)

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test a new sound")
        self.assertContains(response, "managed by its creating technician")
        self.assertNotContains(response, "Add labeled sounds")
        self.assertNotContains(response, "Learn this machine's sound")
        self.assertNotContains(response, "Delete machine profile")
        self.assertNotContains(response, "Labeled recordings")

        for action in ("add_sample", "delete_sample", "train"):
            response = self.client.post(url, {
                "action": action,
                "sample_id": sample.pk,
            })
            self.assertEqual(response.status_code, 403, action)

        sample_audio_url = reverse(
            "machine_audio_sample",
            kwargs={"sample_id": sample.pk},
        )
        self.assertEqual(self.client.get(sample_audio_url).status_code, 403)

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                with patch(
                    "aitdetmaprosapp.views.predict_audio",
                    return_value=("normal", 0.9, 0.1),
                ):
                    response = self.client.post(url, {
                        "action": "analyze",
                        "audio": SimpleUploadedFile(
                            "other-technician-test.wav",
                            b"test recording",
                            content_type="audio/wav",
                        ),
                    })

        analysis = MachineAudioAnalysis.objects.get(
            machine=self.machine,
            user=other_technician,
            model=model,
        )
        self.assertRedirects(response, f"{url}?analysis={analysis.pk}")

    def test_reference_audio_is_shared_but_only_its_uploader_can_remove_it(self):
        contributor = User.objects.create_user(
            username="audio-contributor@example.com",
            email="audio-contributor@example.com",
            password="NotTheSamePass-489!",
        )
        self.client.force_login(self.user)
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                sample = MachineAudioSample(
                    machine=self.machine,
                    user=contributor,
                    label="normal",
                )
                sample.audio.save(
                    "shared-reference.wav",
                    ContentFile(b"shared audio"),
                    save=True,
                )

                response = self.client.get(reverse(
                    "machine_audio_sample",
                    kwargs={"sample_id": sample.pk},
                ))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "audio/wav")
                response.close()

                response = self.client.get(url)
                self.assertContains(response, "machine-audio-samples")
                self.assertContains(response, "Shared")

                response = self.client.post(url, {
                    "action": "delete_sample",
                    "sample_id": sample.pk,
                })
                self.assertEqual(response.status_code, 404)
                self.assertTrue(
                    MachineAudioSample.objects.filter(pk=sample.pk).exists()
                )

    def test_only_creator_can_delete_profile_and_delete_cleans_shared_files(self):
        contributor = User.objects.create_user(
            username="machine-contributor@example.com",
            email="machine-contributor@example.com",
            password="NotTheSamePass-490!",
        )
        delete_url = reverse(
            "delete_machine_profile",
            kwargs={"machine_id": self.machine.pk},
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image_buffer = BytesIO()
                Image.new("RGB", (1, 1), color="blue").save(
                    image_buffer,
                    format="PNG",
                )
                self.machine.image.save(
                    "press.png",
                    ContentFile(image_buffer.getvalue()),
                    save=True,
                )

                sample = MachineAudioSample(
                    machine=self.machine,
                    user=contributor,
                    label="normal",
                )
                sample.audio.save(
                    "reference.wav",
                    ContentFile(b"shared reference"),
                    save=True,
                )
                trained_model = MachineAudioModel.objects.create(
                    machine=self.machine,
                    model_file="",
                    version=1,
                    audio_revision=0,
                    normal_sample_count=5,
                    abnormal_sample_count=5,
                )
                trained_model.model_file.save(
                    "classifier.keras",
                    ContentFile(b"trained model"),
                    save=True,
                )
                analysis = MachineAudioAnalysis(
                    machine=self.machine,
                    user=contributor,
                    model=trained_model,
                    prediction="normal",
                    normal_score=0.8,
                    abnormal_score=0.2,
                )
                analysis.audio.save(
                    "test.wav",
                    ContentFile(b"private test recording"),
                    save=True,
                )
                stored_files = [
                    self.machine.image,
                    sample.audio,
                    trained_model.model_file,
                    analysis.audio,
                ]
                file_names = [
                    (stored_file.storage, stored_file.name)
                    for stored_file in stored_files
                ]

                self.client.force_login(contributor)
                response = self.client.get(delete_url)
                self.assertEqual(response.status_code, 404)

                self.client.force_login(self.user)
                response = self.client.get(delete_url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "trained models")

                response = self.client.post(delete_url)
                self.assertRedirects(response, reverse("machine_profiles"))

                self.assertFalse(MachineProfile.objects.filter(pk=self.machine.pk).exists())
                self.assertFalse(MachineAudioSample.objects.filter(pk=sample.pk).exists())
                self.assertFalse(MachineAudioModel.objects.filter(pk=trained_model.pk).exists())
                self.assertFalse(MachineAudioAnalysis.objects.filter(pk=analysis.pk).exists())
                for storage, name in file_names:
                    self.assertFalse(storage.exists(name))

    def test_owner_can_upload_reference_sample_and_training_is_guarded(self):
        self.client.force_login(self.user)
        MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/old-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        audio = SimpleUploadedFile(
            "normal-press.wav",
            b"reference audio",
            content_type="audio/wav",
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(url, {
                    "action": "add_sample",
                    "label": "normal",
                    "audio": audio,
                })

                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], url)
                sample = MachineAudioSample.objects.get(machine=self.machine)
                self.assertEqual(sample.label, "normal")
                response = self.client.get(url)
                self.assertContains(response, "Reference recordings or model analysis settings")

                response = self.client.post(url, {"action": "train"})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], url)
                response = self.client.get(url)
                self.assertContains(response, "Add at least 5 normal and 5 abnormal")

                response = self.client.post(url, {
                    "action": "delete_sample",
                    "sample_id": sample.pk,
                })
                self.assertEqual(response.status_code, 302)
                self.assertFalse(
                    MachineAudioSample.objects.filter(pk=sample.pk).exists()
                )
                self.machine.refresh_from_db()
                self.assertEqual(self.machine.audio_revision, 2)
                self.assertFalse(sample.audio.storage.exists(sample.audio.name))

    def test_prediction_keeps_uploaded_audio_open_for_analysis_storage(self):
        def fake_audio_worker(arguments, progress_callback=None):
            if arguments[0] == "predict":
                return [{"type": "prediction", "abnormal_score": 0.75}]
            return [{"type": "complete"}]

        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                model.model_file.save(
                    "classifier.keras",
                    ContentFile(b"fake model"),
                    save=True,
                )
                uploaded_audio = SimpleUploadedFile(
                    "recording.wav",
                    b"uploaded recording",
                    content_type="audio/wav",
                )
                with (
                    patch(
                        "aitdetmaprosapp.audio_analysis._run_audio_worker",
                        side_effect=fake_audio_worker,
                    ),
                ):
                    prediction, normal_score, abnormal_score = predict_audio(
                        model,
                        uploaded_audio,
                    )

                self.assertFalse(uploaded_audio.closed)
                self.assertEqual(prediction, "abnormal")
                self.assertAlmostEqual(normal_score, 0.25)
                self.assertAlmostEqual(abnormal_score, 0.75)

                analysis = MachineAudioAnalysis(
                    machine=self.machine,
                    user=self.user,
                    model=model,
                    prediction=prediction,
                    normal_score=normal_score,
                    abnormal_score=abnormal_score,
                )
                analysis.audio.save(
                    uploaded_audio.name,
                    uploaded_audio,
                    save=True,
                )
                self.assertTrue(
                    analysis.audio.storage.exists(analysis.audio.name)
                )

    def test_analysis_is_saved_and_result_shows_for_its_machine(self):
        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/test-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        self.client.force_login(self.user)
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                with patch(
                    "aitdetmaprosapp.views.predict_audio",
                    return_value=("abnormal", 0.18, 0.82),
                ):
                    response = self.client.post(url, {
                        "action": "analyze",
                        "audio": SimpleUploadedFile(
                            "new-recording.wav",
                            b"test recording",
                            content_type="audio/wav",
                        ),
                    })

                analysis = MachineAudioAnalysis.objects.get(machine=self.machine)
                self.assertEqual(analysis.model, model)
                self.assertEqual(analysis.prediction, "abnormal")
                self.assertAlmostEqual(analysis.normal_score, 0.18)
                self.assertAlmostEqual(analysis.abnormal_score, 0.82)
                self.assertRedirects(
                    response,
                    f"{url}?analysis={analysis.pk}",
                )

                response = self.client.get(
                    url,
                    {"analysis": analysis.pk},
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Potential anomaly")
                self.assertContains(response, "82%")

    def test_ajax_analysis_returns_json_redirect_for_processing_overlay(self):
        MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/test-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        self.client.force_login(self.user)
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )
        analyze_url = reverse(
            "machine_profile_analyze",
            kwargs={"machine_id": self.machine.pk},
        )
        page = self.client.get(url)
        self.assertContains(page, "data-analysis-form")
        self.assertContains(page, f'action="{analyze_url}"')
        self.assertContains(page, "data-analysis-loader")
        self.assertContains(page, 'role="progressbar"')

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                with patch(
                    "aitdetmaprosapp.views.predict_audio",
                    return_value=("normal", 0.9, 0.1),
                ):
                    response = self.client.post(
                        analyze_url,
                        {
                            "action": "analyze",
                            "audio": SimpleUploadedFile(
                                "ajax-recording.wav",
                                b"test recording",
                                content_type="audio/wav",
                            ),
                        },
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                        HTTP_ACCEPT="application/json",
                    )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["message"], "Sound analysis completed.")
        analysis = MachineAudioAnalysis.objects.get(machine=self.machine)
        self.assertEqual(
            response.json()["redirect_url"],
            f"{url}?analysis={analysis.pk}",
        )

    def test_ajax_analysis_returns_field_errors_as_json(self):
        MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/test-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        self.client.force_login(self.user)
        url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )

        response = self.client.post(
            url,
            {"action": "analyze"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("audio", response.json()["errors"])

    def test_audio_features_and_cnn_training_round_trip(self):
        import numpy as np
        import soundfile
        import tensorflow as tf

        sample_rate = 22050
        time = np.arange(sample_rate * 2) / sample_rate

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                training_samples = {"normal": [], "abnormal": []}
                for label, frequency in (("normal", 180), ("abnormal", 1400)):
                    for index in range(5):
                        signal = 0.5 * np.sin(
                            2 * np.pi * (frequency + index * 3) * time
                        )
                        audio_buffer = BytesIO()
                        soundfile.write(
                            audio_buffer,
                            signal.astype(np.float32),
                            sample_rate,
                            format="WAV",
                        )
                        sample = MachineAudioSample(
                            machine=self.machine,
                            user=self.user,
                            label=label,
                        )
                        sample.audio.save(
                            f"{label}-{index}.wav",
                            ContentFile(audio_buffer.getvalue()),
                            save=True,
                        )
                        training_samples[label].append(sample)

                first_sample = training_samples["normal"][0]
                features = extract_log_mel(first_sample.audio.path)
                self.assertEqual(features.shape, (64, 256, 1))
                self.assertTrue(np.isfinite(features).all())

                classifier = _create_classifier()
                first_convolution = next(
                    layer
                    for layer in classifier.layers
                    if isinstance(layer, tf.keras.layers.Conv2D)
                )
                self.assertEqual(
                    tuple(first_convolution.input.shape[1:3]),
                    (32, 128),
                )
                del classifier

                progress_updates = []
                trained_model = train_machine_model(
                    self.machine,
                    progress_callback=progress_updates.append,
                )
                self.assertTrue(any(
                    "batch 1 of 4" in update["message"]
                    for update in progress_updates
                ))
                self.assertTrue(any(
                    "completed epoch" in update["message"]
                    for update in progress_updates
                ))
                self.assertEqual(trained_model.normal_sample_count, 5)
                self.assertEqual(trained_model.abnormal_sample_count, 5)
                self.assertTrue(trained_model.is_current)

                def uploaded_tone(frequency, filename):
                    audio_buffer = BytesIO()
                    signal = 0.5 * np.sin(2 * np.pi * frequency * time)
                    soundfile.write(
                        audio_buffer,
                        signal.astype(np.float32),
                        sample_rate,
                        format="WAV",
                    )
                    return SimpleUploadedFile(
                        filename,
                        audio_buffer.getvalue(),
                        content_type="audio/wav",
                    )

                normal_result = predict_audio(
                    trained_model,
                    uploaded_tone(198, "held-out-normal.wav"),
                )
                abnormal_result = predict_audio(
                    trained_model,
                    uploaded_tone(1460, "held-out-abnormal.wav"),
                )
                final_training_stage = next(
                    update["message"]
                    for update in progress_updates
                    if "Validation complete" in update["message"]
                )
                self.assertEqual(
                    normal_result[0],
                    "normal",
                    f"{normal_result}; {final_training_stage}",
                )
                self.assertGreater(normal_result[1], 0.8)
                self.assertGreater(abnormal_result[2], 0.8)
                self.assertAlmostEqual(
                    normal_result[1] + normal_result[2],
                    1.0,
                    places=5,
                )
                self.assertAlmostEqual(
                    abnormal_result[1] + abnormal_result[2],
                    1.0,
                    places=5,
                )

    def test_prediction_scores_never_claim_zero_or_complete_certainty(self):
        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="machine_audio/models/test-model.keras",
            version=1,
            audio_revision=0,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        cases = (
            (0.0, "normal", 0.99, 0.01),
            (1.0, "abnormal", 0.01, 0.99),
        )

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                model.model_file.save(
                    "classifier.keras",
                    ContentFile(b"fake model"),
                    save=True,
                )
                for abnormal_output, expected_prediction, normal, abnormal in cases:
                    with patch(
                        "aitdetmaprosapp.audio_analysis._run_audio_worker",
                        side_effect=lambda arguments, progress_callback=None: (
                            [{"type": "prediction", "abnormal_score": abnormal_output}]
                            if arguments[0] == "predict"
                            else [{"type": "complete"}]
                        ),
                    ):
                        prediction, normal_score, abnormal_score = predict_audio(
                            model,
                            SimpleUploadedFile(
                                "recording.wav",
                                b"uploaded recording",
                                content_type="audio/wav",
                            ),
                        )

                    self.assertEqual(prediction, expected_prediction)
                    self.assertAlmostEqual(normal_score, normal)
                    self.assertAlmostEqual(abnormal_score, abnormal)

    def test_old_classifier_model_requires_retraining_before_analysis(self):
        model = MachineAudioModel.objects.create(
            machine=self.machine,
            model_file="",
            version=1,
            audio_revision=self.machine.audio_revision,
            classifier_revision=1,
            normal_sample_count=5,
            abnormal_sample_count=5,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "machine_profile_analyze",
                kwargs={"machine_id": self.machine.pk},
            ),
            {
                "action": "analyze",
                "audio": SimpleUploadedFile(
                    "recording.wav",
                    b"recording",
                    content_type="audio/wav",
                ),
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            HTTP_ACCEPT="application/json",
        )

        self.assertFalse(model.is_current)
        self.assertEqual(response.status_code, 409)
        self.assertIn("model analysis settings changed", response.json()["message"])

    def test_silence_is_rejected(self):
        import numpy as np
        import soundfile

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = f"{temporary_directory}\\silence.wav"
            soundfile.write(path, np.zeros(22050, dtype=np.float32), 22050)
            with self.assertRaises(AudioProcessingError):
                extract_log_mel(path)


class MachineAudioTrainingJobTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="training-owner@example.com",
            email="training-owner@example.com",
            password="NotTheSamePass-487!",
        )
        self.machine = MachineProfile.objects.create(
            user=self.user,
            name="Training Test Press",
            description="Machine used to test background model training.",
        )
        UserProfile.objects.create(
            user=self.user,
            phone="+14155552673",
            company="Example Company",
            role="Maintenance Technician",
        )
        self.client.force_login(self.user)
        self.machine_url = reverse(
            "machine_profile_detail",
            kwargs={"machine_id": self.machine.pk},
        )

    def _add_training_samples(self):
        for label in ("normal", "abnormal"):
            for index in range(5):
                sample = MachineAudioSample(
                    machine=self.machine,
                    user=self.user,
                    label=label,
                )
                sample.audio.save(
                    f"{label}-{index}.wav",
                    ContentFile(b"reference audio"),
                    save=True,
                )

    def _wait_for_job(self, status_url):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = self.client.get(status_url)
            self.assertEqual(response.status_code, 200)
            result = response.json()
            if result["status"] in {
                MachineAudioTrainingJob.Status.COMPLETED,
                MachineAudioTrainingJob.Status.FAILED,
            }:
                return result
            time.sleep(0.01)
        self.fail("The machine audio training job did not finish in time.")

    def test_training_script_avoids_form_action_name_clobbering(self):
        response = self.client.get(self.machine_url)
        self.assertContains(response, 'name="action" value="train"')

        script_path = (
            Path(__file__).resolve().parent.parent
            / "static"
            / "js"
            / "machine-audio.js"
        )
        script = script_path.read_text(encoding="utf-8")
        self.assertIn(
            'form.getAttribute("action") || window.location.href',
            script,
        )

    def test_ajax_training_reports_progress_saves_model_and_allows_testing(self):
        training_started = threading.Event()
        continue_training = threading.Event()
        batch_sizes = []

        def fake_audio_worker(arguments, progress_callback=None):
            if arguments[0] != "train":
                return [{"type": "complete"}]

            batch_sizes.append(
                int(arguments[arguments.index("--batch-size") + 1])
            )
            model_path = Path(arguments[arguments.index("--model") + 1])
            model_path.write_bytes(b"trained model")
            if progress_callback is not None:
                progress_callback({
                    "progress": 31,
                    "message": "CNN ready. Starting model training…",
                })
                progress_callback({
                    "progress": 33,
                    "message": "Training CNN — epoch 1 of 1, batch 1 of 5…",
                })
            training_started.set()
            if not continue_training.wait(timeout=5):
                raise TimeoutError("Test training was not released.")
            if progress_callback is not None:
                progress_callback({
                    "progress": 90,
                    "message": "Training CNN — completed epoch 1 of 1…",
                })
            return [{"type": "complete"}]

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self._add_training_samples()
                training_page = self.client.get(self.machine_url)
                self.assertContains(training_page, "data-training-form")
                self.assertContains(training_page, "data-loading-kicker")
                with (
                    patch.object(
                        MachineAudioSample._meta.get_field("audio"),
                        "storage",
                        StorageWithoutPath(location=media_root),
                    ),
                    patch(
                        "aitdetmaprosapp.audio_analysis._run_audio_worker",
                        side_effect=fake_audio_worker,
                    ),
                    patch("aitdetmaprosapp.audio_analysis.TRAINING_EPOCHS", 1),
                ):
                    response = self.client.post(
                        self.machine_url,
                        {"action": "train"},
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                        HTTP_ACCEPT="application/json",
                    )
                    self.assertEqual(response.status_code, 202)
                    status_url = response.json()["status_url"]
                    self.assertTrue(training_started.wait(timeout=5))
                    running_status = self.client.get(status_url).json()
                    self.assertEqual(
                        running_status["status"],
                        MachineAudioTrainingJob.Status.RUNNING,
                    )
                    self.assertGreater(running_status["progress"], 30)
                    self.assertIn("batch 1 of 5", running_status["message"])

                    continue_training.set()
                    completed_status = self._wait_for_job(status_url)

                self.assertEqual(
                    completed_status["status"],
                    MachineAudioTrainingJob.Status.COMPLETED,
                )
                self.assertEqual(batch_sizes, [2])
                trained_model = MachineAudioModel.objects.get(
                    machine=self.machine,
                )
                self.assertTrue(trained_model.model_file.storage.exists(
                    trained_model.model_file.name,
                ))
                self.assertEqual(
                    completed_status["redirect_url"],
                    self.machine_url,
                )
                self.assertContains(
                    self.client.get(self.machine_url),
                    "data-analysis-form",
                )

                analyze_url = reverse(
                    "machine_profile_analyze",
                    kwargs={"machine_id": self.machine.pk},
                )
                with patch(
                    "aitdetmaprosapp.views.predict_audio",
                    return_value=("normal", 0.9, 0.1),
                ):
                    analysis_response = self.client.post(
                        analyze_url,
                        {
                            "action": "analyze",
                            "audio": SimpleUploadedFile(
                                "test-recording.wav",
                                b"recording",
                                content_type="audio/wav",
                            ),
                        },
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                        HTTP_ACCEPT="application/json",
                    )
                self.assertEqual(analysis_response.status_code, 200)
                self.assertEqual(
                    MachineAudioAnalysis.objects.get(
                        machine=self.machine,
                    ).model_id,
                    trained_model.pk,
                )

    def test_training_worker_waits_until_job_transaction_commits(self):
        worker_started = threading.Event()

        with patch(
            "aitdetmaprosapp.views._run_machine_audio_training",
            side_effect=lambda job_id: worker_started.set(),
        ):
            with transaction.atomic():
                response = self.client.post(
                    self.machine_url,
                    {"action": "train"},
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                    HTTP_ACCEPT="application/json",
                )
                self.assertEqual(response.status_code, 202)
                self.assertFalse(worker_started.is_set())

            self.assertTrue(worker_started.wait(timeout=2))

    def test_ajax_training_exposes_invalid_reference_audio_error(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self._add_training_samples()
                with patch(
                    "aitdetmaprosapp.audio_analysis._run_audio_worker",
                    side_effect=AudioWorkerInputError(
                        0,
                        "This recording is invalid.",
                    ),
                ):
                    response = self.client.post(
                        self.machine_url,
                        {"action": "train"},
                        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                        HTTP_ACCEPT="application/json",
                    )
                    self.assertEqual(response.status_code, 202)
                    result = self._wait_for_job(response.json()["status_url"])

        self.assertEqual(result["status"], MachineAudioTrainingJob.Status.FAILED)
        self.assertIn("invalid", result["error"])

    def test_training_status_is_restricted_to_machine_owner(self):
        job = MachineAudioTrainingJob.objects.create(
            machine=self.machine,
            user=self.user,
        )
        other_user = User.objects.create_user(
            username="other-training-user@example.com",
            email="other-training-user@example.com",
            password="NotTheSamePass-488!",
        )
        self.client.force_login(other_user)

        response = self.client.get(reverse(
            "machine_audio_training_status",
            kwargs={
                "machine_id": self.machine.pk,
                "job_id": job.pk,
            },
        ))

        self.assertEqual(response.status_code, 403)

    def test_missing_training_job_returns_actionable_not_found_response(self):
        response = self.client.get(reverse(
            "machine_audio_training_status",
            kwargs={
                "machine_id": self.machine.pk,
                "job_id": 999999,
            },
        ))

        self.assertEqual(response.status_code, 404)
        self.assertIn("persistent database", response.json()["message"])
