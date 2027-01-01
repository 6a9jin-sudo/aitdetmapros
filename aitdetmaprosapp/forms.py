from pathlib import Path
import unicodedata
import phonenumbers

from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Q

from allauth.socialaccount.forms import SignupForm

from .models import (
    MachineAudioSample,
    MachineProfile,
    MachineProfileRating,
    UserProfile,
    is_email_address,
)


PERSON_NAME_HELP_TEXT = "Use letters, spaces, apostrophes, or hyphens."
_NAME_SEPARATORS = frozenset({" ", "'", "’", "-", "‐", "‑", "‒", "–", "—"})


def validate_person_name(value, name_part):
    value = unicodedata.normalize("NFC", value).strip()
    error_message = (
        f"Enter a valid {name_part} name. "
        "Use letters, spaces, apostrophes, or hyphens."
    )
    if not value:
        raise ValidationError(error_message)

    for index, character in enumerate(value):
        category = unicodedata.category(character)
        if category.startswith("L"):
            continue
        if category.startswith("M"):
            if index == 0 or not unicodedata.category(
                value[index - 1]
            ).startswith(("L", "M")):
                raise ValidationError(error_message)
            continue
        if (
            character in _NAME_SEPARATORS
            and index > 0
            and index < len(value) - 1
            and unicodedata.category(value[index - 1]).startswith(("L", "M"))
            and unicodedata.category(value[index + 1]).startswith("L")
        ):
            continue
        raise ValidationError(error_message)

    return value


def validate_company_name(value):
    company = value.strip()
    if not company:
        raise ValidationError("Company name is required.")
    if is_email_address(company):
        raise ValidationError("Enter a company name, not an email address.")
    return company


# ==========================================
# INTERNATIONAL PHONE VALIDATION
# ==========================================

def validate_international_phone(value):

    if not value:
        raise ValidationError("Phone number is required.")

    try:

        number = phonenumbers.parse(value, None)

        if not phonenumbers.is_valid_number(number):
            raise ValidationError("Enter a valid phone number.")

        return phonenumbers.format_number(
            number,
            phonenumbers.PhoneNumberFormat.E164
        )

    except phonenumbers.NumberParseException:

        raise ValidationError(
            "Enter a valid international phone number."
        )


# ==========================================
# REGISTRATION FORM
# ==========================================

class RegistrationForm(forms.Form):

    ROLE_CHOICES = [

        ("Machine Operator", "Machine Operator"),

        ("Maintenance Technician", "Maintenance Technician"),

    ]

    first_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter first name",
            "autocomplete": "given-name",
        })
    )

    last_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter last name",
            "autocomplete": "family-name",
        })
    )

    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            "class": "form-input",
            "placeholder": "Enter email address",
            "autocomplete": "email",
        })
    )

    phone = forms.CharField(
        max_length=30,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter phone number",
            "type": "tel",
            "autocomplete": "tel",
        })
    )

    company = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter company name",
        })
    )

    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        widget=forms.Select(attrs={
            "class": "form-input",
        })
    )

    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            "class": "form-input",
            "placeholder": "Create password",
            "autocomplete": "new-password",
        })
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            "class": "form-input",
            "placeholder": "Confirm password",
            "autocomplete": "new-password",
        })
    )

    def clean_first_name(self):
        return validate_person_name(
            self.cleaned_data["first_name"],
            "first",
        )

    def clean_last_name(self):
        return validate_person_name(
            self.cleaned_data["last_name"],
            "last",
        )

    def clean_email(self):

        email = self.cleaned_data["email"].strip().lower()

        if User.objects.filter(
            Q(email__iexact=email) | Q(username__iexact=email)
        ).exists():

            raise ValidationError(
                "An account with this email already exists."
            )

        return email

    def clean_phone(self):

        return validate_international_phone(
            self.cleaned_data["phone"]
        )

    def clean_company(self):
        return validate_company_name(self.cleaned_data["company"])

    def clean(self):

        cleaned_data = super().clean()

        password = cleaned_data.get("password")

        confirm_password = cleaned_data.get("confirm_password")

        if password:
            password_user = User(
                username=cleaned_data.get("email", ""),
                email=cleaned_data.get("email", ""),
                first_name=cleaned_data.get("first_name", ""),
                last_name=cleaned_data.get("last_name", ""),
            )
            try:
                validate_password(password, user=password_user)
            except ValidationError as error:
                self.add_error("password", error)

        if password and confirm_password and password != confirm_password:

            self.add_error(
                "confirm_password",
                "Passwords do not match."
            )

        return cleaned_data


# ==========================================
# GOOGLE SOCIAL SIGNUP FORM
# ==========================================

class SocialSignupForm(SignupForm):

    field_order = [
        "first_name",
        "last_name",
        "email",
        "phone",
        "role",
        "company",
        "password1",
        "password2",
    ]

    first_name = forms.CharField(
        max_length=150,
        label="First name",
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "autocomplete": "given-name",
        })
    )

    last_name = forms.CharField(
        max_length=150,
        label="Last name",
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "autocomplete": "family-name",
        })
    )

    password1 = forms.CharField(
        label="Create password",
        widget=forms.PasswordInput(attrs={
            "class": "form-input",
            "autocomplete": "new-password",
        })
    )

    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={
            "class": "form-input",
            "autocomplete": "new-password",
        })
    )

    phone = forms.CharField(
        max_length=30,
        label="Phone Number",
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter phone number",
            "type": "tel",
        })
    )

    company = forms.CharField(
        max_length=150,
        label="Company",
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Enter company name",
        })
    )

    role = forms.ChoiceField(
        label="Your Role",
        choices=[
            ("Machine Operator", "Machine Operator"),
            ("Maintenance Technician", "Maintenance Technician"),
        ],
        widget=forms.Select(attrs={
            "class": "form-input",
        })
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if "email" in self.fields:
            self.fields["email"].disabled = True
            self.fields["email"].widget.attrs.update({
                "class": "form-input",
                "autocomplete": "email",
            })

        if "username" in self.fields:
            self._signup_fields["username"]["required"] = False
            self.fields["username"].required = False
            self.fields["username"].widget = forms.HiddenInput()

    def clean_first_name(self):
        return validate_person_name(
            self.cleaned_data["first_name"],
            "first",
        )

    def clean_last_name(self):
        return validate_person_name(
            self.cleaned_data["last_name"],
            "last",
        )

    def clean_phone(self):
        return validate_international_phone(self.cleaned_data["phone"])

    def clean_company(self):
        return validate_company_name(self.cleaned_data["company"])

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password1")
        confirm_password = cleaned_data.get("password2")

        if password:
            password_user = User(
                email=cleaned_data.get("email", ""),
                first_name=cleaned_data.get("first_name", ""),
                last_name=cleaned_data.get("last_name", ""),
            )
            try:
                validate_password(password, user=password_user)
            except ValidationError as error:
                self.add_error("password1", error)

        if password and confirm_password and password != confirm_password:
            self.add_error("password2", "Passwords do not match.")

        return cleaned_data

    def save(self, request):
        with transaction.atomic():
            return super().save(request)

    def custom_signup(self, request, user):
        UserProfile.objects.update_or_create(
            user=user,
            defaults={
                "phone": self.cleaned_data["phone"],
                "company": self.cleaned_data["company"],
                "role": self.cleaned_data["role"],
            }
        )


class ProfileUpdateForm(forms.Form):

    ROLE_CHOICES = [

        ("Machine Operator", "Machine Operator"),

        ("Maintenance Technician", "Maintenance Technician"),

        ("Admin", "Admin"),

    ]

    first_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "First name",
        })
    )

    last_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Last name",
        })
    )

    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            "class": "form-input",
            "placeholder": "Email address",
        })
    )

    phone = forms.CharField(
        max_length=30,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Phone number",
            "type": "tel",
        })
    )

    company = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            "class": "form-input",
            "placeholder": "Company name",
        })
    )

    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        widget=forms.Select(attrs={
            "class": "form-input",
        })
    )

    profile_picture = forms.ImageField(
        required=False,
        widget=forms.FileInput(attrs={
            "accept": "image/jpeg,image/png,image/webp",
        })
    )

    remove_profile_picture = forms.BooleanField(
        required=False
    )

    def __init__(self, *args, user=None, profile=None, **kwargs):

        super().__init__(*args, **kwargs)

        self.user = user

        self.profile = profile

        if user and profile:

            self.fields["first_name"].initial = user.first_name

            self.fields["last_name"].initial = user.last_name

            self.fields["email"].initial = user.email

            self.fields["phone"].initial = profile.phone

            self.fields["company"].initial = profile.company_display

            self.fields["role"].initial = profile.role
            self.fields["role"].disabled = True

            # Normal users cannot promote themselves to Admin.

            if profile.role != "Admin":

                self.fields["role"].choices = [

                    choice
                    for choice in self.fields["role"].choices
                    if choice[0] != "Admin"

                ]

    def clean_first_name(self):
        return validate_person_name(
            self.cleaned_data["first_name"],
            "first",
        )

    def clean_last_name(self):
        return validate_person_name(
            self.cleaned_data["last_name"],
            "last",
        )

    def clean_email(self):

        email = self.cleaned_data["email"].strip().lower()

        if User.objects.filter(
            Q(email__iexact=email) | Q(username__iexact=email)
        ).exclude(pk=self.user.pk).exists():

            raise ValidationError("This email is already being used.")

        return email

    def clean_phone(self):

        return validate_international_phone(
            self.cleaned_data["phone"]
        )

    def clean_company(self):
        return validate_company_name(self.cleaned_data["company"])

    def clean_profile_picture(self):

        picture = self.cleaned_data.get("profile_picture")

        if picture:

            if picture.size > 5 * 1024 * 1024:

                raise ValidationError(
                    "Image size must not exceed 5 MB."
                )

            allowed_types = [
                "image/jpeg",
                "image/png",
                "image/webp",
            ]

            if picture.content_type not in allowed_types:

                raise ValidationError(
                    "Only JPG, PNG and WEBP images are allowed."
                )

        return picture

    def save(self):

        if not self.is_valid():

            raise ValueError(
                "Cannot save an invalid profile form."
            )

        user = self.user
        profile = self.profile
        new_picture = self.cleaned_data.get("profile_picture")
        remove_picture = self.cleaned_data.get("remove_profile_picture")
        old_picture = profile.profile_picture

        try:
            with transaction.atomic():
                user.first_name = self.cleaned_data["first_name"]
                user.last_name = self.cleaned_data["last_name"]
                user.email = self.cleaned_data["email"]
                user.username = self.cleaned_data["email"]
                user.save(update_fields=[
                    "first_name",
                    "last_name",
                    "email",
                    "username",
                ])

                profile.phone = self.cleaned_data["phone"]
                profile.company = self.cleaned_data["company"]
                profile.role = self.cleaned_data["role"]

                if new_picture:
                    profile.profile_picture = new_picture
                elif remove_picture:
                    profile.profile_picture = None

                profile.save(update_fields=[
                    "phone",
                    "company",
                    "role",
                    "profile_picture",
                ])
        except DatabaseError:
            if new_picture:
                profile.profile_picture.delete(save=False)
            raise

        if old_picture and (
            new_picture or remove_picture
        ):
            transaction.on_commit(
                lambda: old_picture.delete(save=False)
            )

        return profile


class MachineProfileForm(forms.ModelForm):
    class Meta:
        model = MachineProfile
        fields = ["name", "description", "image"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": "e.g. CNC Milling Machine",
            }),
            "description": forms.Textarea(attrs={
                "class": "form-input",
                "placeholder": "Add details about this machine...",
                "rows": 4,
            }),
            "image": forms.FileInput(attrs={
                "accept": "image/jpeg,image/png,image/webp",
                "class": "machine-image-input",
            }),
        }

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise ValidationError("Machine name is required.")
        return name

    def clean_description(self):
        description = self.cleaned_data["description"].strip()
        if not description:
            raise ValidationError("Description is required.")
        return description

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            if image.size > 5 * 1024 * 1024:
                raise ValidationError("Image size must not exceed 5 MB.")
            if image.content_type not in {
                "image/jpeg",
                "image/png",
                "image/webp",
            }:
                raise ValidationError("Only JPG, PNG and WEBP images are allowed.")
        return image


ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".webm", ".m4a", ".flac"}
MAX_AUDIO_UPLOAD_SIZE = 25 * 1024 * 1024


def validate_audio_upload(audio):
    if not audio:
        raise ValidationError("Choose an audio recording.")

    if audio.size > MAX_AUDIO_UPLOAD_SIZE:
        raise ValidationError("Audio files must be 25 MB or smaller.")

    if Path(audio.name).suffix.lower() not in ALLOWED_AUDIO_EXTENSIONS:
        raise ValidationError("Upload a WAV, MP3, OGG, WEBM, M4A or FLAC audio file.")

    return audio


class MachineAudioSampleForm(forms.ModelForm):
    class Meta:
        model = MachineAudioSample
        fields = ["label", "audio"]
        widgets = {
            "label": forms.Select(attrs={"class": "form-input"}),
            "audio": forms.FileInput(attrs={
                "class": "machine-image-input",
                "accept": "audio/wav,audio/mpeg,audio/ogg,audio/webm,audio/mp4,audio/flac,.m4a",
            }),
        }

    def clean_audio(self):
        return validate_audio_upload(self.cleaned_data.get("audio"))


class MachineAudioAnalysisForm(forms.Form):
    audio = forms.FileField(
        widget=forms.FileInput(attrs={
            "id": "analysis-audio-input",
            "class": "machine-image-input",
            "accept": "audio/wav,audio/mpeg,audio/ogg,audio/webm,audio/mp4,audio/flac,.m4a",
        })
    )

    def clean_audio(self):
        return validate_audio_upload(self.cleaned_data.get("audio"))


class MachineProfileRatingForm(forms.ModelForm):
    stars = forms.TypedChoiceField(
        choices=MachineProfileRating.RATING_CHOICES,
        coerce=int,
        widget=forms.RadioSelect(attrs={"class": "machine-rating-input"}),
    )

    class Meta:
        model = MachineProfileRating
        fields = ["stars"]