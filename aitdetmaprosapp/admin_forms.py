from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.db.models import Q

from .forms import (
    PERSON_NAME_HELP_TEXT,
    validate_company_name,
    validate_international_phone,
    validate_person_name,
)
from .models import UserProfile


class AdminUserForm(forms.Form):

    first_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "glass-input",
            "placeholder": "Enter first name"
        })
    )

    last_name = forms.CharField(
        max_length=150,
        help_text=PERSON_NAME_HELP_TEXT,
        widget=forms.TextInput(attrs={
            "class": "glass-input",
            "placeholder": "Enter last name"
        })
    )

    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            "class": "glass-input",
            "placeholder": "Enter email address"
        })
    )

    phone = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={
            "class": "glass-input",
            "placeholder": "International phone number (+...)"
        })
    )

    company = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            "class": "glass-input",
            "placeholder": "Enter company name"
        })
    )

    role = forms.ChoiceField(
        choices=UserProfile.ROLE_CHOICES,
        widget=forms.Select(attrs={
            "class": "glass-input"
        })
    )

    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={
            "class": "glass-input",
            "placeholder": "Enter password"
        })
    )

    is_active = forms.BooleanField(
        required=False,
        initial=True
    )

    def __init__(self, *args, instance=None, **kwargs):

        self.instance = instance

        super().__init__(*args, **kwargs)

        if instance:

            profile = instance.userprofile

            self.fields["first_name"].initial = instance.first_name
            self.fields["last_name"].initial = instance.last_name
            self.fields["email"].initial = instance.email
            self.fields["phone"].initial = profile.phone
            self.fields["company"].initial = profile.company_display
            self.fields["role"].initial = profile.role
            self.fields["is_active"].initial = instance.is_active

            self.fields["password"].help_text = (
                "Leave blank to keep the existing password."
            )

        else:

            self.fields["password"].required = True

    def clean_email(self):

        email = self.cleaned_data["email"].strip().lower()

        existing = User.objects.filter(
            Q(email__iexact=email) | Q(username__iexact=email)
        )

        if self.instance:
            existing = existing.exclude(pk=self.instance.pk)

        if existing.exists():
            raise forms.ValidationError(
                "An account with this email already exists."
            )

        return email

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
        return validate_international_phone(
            self.cleaned_data["phone"]
        )

    def clean_company(self):
        return validate_company_name(self.cleaned_data["company"])

    def clean_password(self):

        password = self.cleaned_data.get("password")

        if password:
            validate_password(password, self.instance)

        return password