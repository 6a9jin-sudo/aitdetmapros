from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
    validate_email,
)

from .storage import (
    audio_upload_storage,
    image_upload_storage,
    trained_model_upload_storage,
)

CURRENT_AUDIO_CLASSIFIER_REVISION = 2


phone_validator = RegexValidator(
    regex=r'^\+?[\d\s()-]{7,20}$',
    message='Enter a valid phone number.'
)


def is_email_address(value):
    try:
        validate_email(value.strip())
    except ValidationError:
        return False
    return True


class UserProfile(models.Model):

    ROLE_CHOICES = [
        ('Machine Operator', 'Machine Operator'),
        ('Maintenance Technician', 'Maintenance Technician'),
        ('Admin', 'Admin'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE
    )

    phone = models.CharField(
        max_length=20,
        validators=[phone_validator]
    )

    company = models.CharField(
        max_length=150
    )

    role = models.CharField(
        max_length=50,
        choices=ROLE_CHOICES
    )

    is_verified = models.BooleanField(default=False)

    profile_picture = models.ImageField(
        upload_to='profile_pictures/',
        storage=image_upload_storage,
        blank=True,
        null=True
    )

    def __str__(self):
        return f"{self.user.username} - {self.role}"

    @property
    def company_display(self):
        company = self.company.strip()
        return "" if is_email_address(company) else company


class MachineProfile(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="machine_profiles",
    )
    name = models.CharField(max_length=120)
    description = models.TextField()
    image = models.ImageField(
        upload_to="machine_profiles/",
        storage=image_upload_storage,
        blank=True,
    )
    audio_revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name


class MachineAudioSample(models.Model):
    class Label(models.TextChoices):
        NORMAL = "normal", "Normal"
        ABNORMAL = "abnormal", "Abnormal"

    machine = models.ForeignKey(
        MachineProfile,
        on_delete=models.CASCADE,
        related_name="audio_samples",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="machine_audio_samples",
    )
    label = models.CharField(max_length=8, choices=Label.choices)
    audio = models.FileField(
        upload_to="machine_audio/references/%Y/%m/%d/",
        storage=audio_upload_storage,
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"{self.machine.name} - {self.get_label_display()} sample"


class MachineAudioModel(models.Model):
    machine = models.ForeignKey(
        MachineProfile,
        on_delete=models.CASCADE,
        related_name="audio_models",
    )
    model_file = models.FileField(
        upload_to="machine_audio/models/",
        storage=trained_model_upload_storage,
    )
    version = models.PositiveIntegerField()
    audio_revision = models.PositiveIntegerField(default=0)
    classifier_revision = models.PositiveSmallIntegerField(
        default=CURRENT_AUDIO_CLASSIFIER_REVISION,
    )
    normal_sample_count = models.PositiveIntegerField()
    abnormal_sample_count = models.PositiveIntegerField()
    trained_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["machine", "version"],
                name="unique_machine_audio_model_version",
            ),
        ]

    def __str__(self):
        return f"{self.machine.name} audio model v{self.version}"

    @property
    def is_current(self):
        return (
            self.audio_revision == self.machine.audio_revision
            and self.classifier_revision == CURRENT_AUDIO_CLASSIFIER_REVISION
        )


class MachineAudioTrainingJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    machine = models.ForeignKey(
        MachineProfile,
        on_delete=models.CASCADE,
        related_name="audio_training_jobs",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="machine_audio_training_jobs",
    )
    trained_model = models.ForeignKey(
        MachineAudioModel,
        on_delete=models.SET_NULL,
        related_name="training_jobs",
        blank=True,
        null=True,
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    progress = models.PositiveSmallIntegerField(default=0)
    stage = models.CharField(max_length=200, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["machine"],
                condition=models.Q(status__in=["queued", "running"]),
                name="unique_active_machine_audio_training",
            ),
        ]

    def __str__(self):
        return f"{self.machine.name} training job ({self.get_status_display()})"


class MachineAudioAnalysis(models.Model):
    class Prediction(models.TextChoices):
        NORMAL = "normal", "Likely normal"
        ABNORMAL = "abnormal", "Potential anomaly"

    machine = models.ForeignKey(
        MachineProfile,
        on_delete=models.CASCADE,
        related_name="audio_analyses",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="machine_audio_analyses",
    )
    model = models.ForeignKey(
        MachineAudioModel,
        on_delete=models.CASCADE,
        related_name="analyses",
    )
    audio = models.FileField(
        upload_to="machine_audio/tests/%Y/%m/%d/",
        storage=audio_upload_storage,
    )
    prediction = models.CharField(max_length=8, choices=Prediction.choices)
    normal_score = models.FloatField()
    abnormal_score = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.machine.name} - {self.get_prediction_display()}"

    @property
    def normal_percent(self):
        return round(self.normal_score * 100)

    @property
    def abnormal_percent(self):
        return round(self.abnormal_score * 100)


class MachineProfileRating(models.Model):
    RATING_CHOICES = [
        (5, "5 stars"),
        (4, "4 stars"),
        (3, "3 stars"),
        (2, "2 stars"),
        (1, "1 star"),
    ]

    machine = models.ForeignKey(
        MachineProfile,
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="machine_profile_ratings",
    )
    analysis = models.ForeignKey(
        MachineAudioAnalysis,
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    stars = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["machine", "user"],
                name="unique_machine_profile_rating_per_user",
            ),
            models.CheckConstraint(
                condition=models.Q(stars__gte=1, stars__lte=5),
                name="machine_profile_rating_stars_1_to_5",
            ),
        ]

    def __str__(self):
        return f"{self.machine.name} - {self.stars}/5 by {self.user.username}"