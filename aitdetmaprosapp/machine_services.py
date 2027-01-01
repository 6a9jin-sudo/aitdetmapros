from django.db import transaction
from django.db.models import F

from .models import (
    MachineAudioAnalysis,
    MachineAudioSample,
    MachineProfile,
    UserProfile,
)


def _machine_stored_files(machine):
    stored_files = [machine.image]
    stored_files.extend(
        sample.audio for sample in machine.audio_samples.all()
    )
    stored_files.extend(
        model.model_file for model in machine.audio_models.all()
    )
    stored_files.extend(
        analysis.audio for analysis in machine.audio_analyses.all()
    )
    return stored_files


def _delete_stored_files(stored_files):
    for stored_file in stored_files:
        if stored_file and stored_file.name:
            stored_file.delete(save=False)


def delete_machine_profile_and_files(machine):
    stored_files = _machine_stored_files(machine)
    machine_name = machine.name

    with transaction.atomic():
        machine.delete()

    _delete_stored_files(stored_files)
    return machine_name


def delete_user_and_machine_assets(user):
    owned_machines = list(
        MachineProfile.objects.filter(user=user).prefetch_related(
            "audio_samples",
            "audio_models",
            "audio_analyses",
        )
    )
    stored_files = [
        stored_file
        for machine in owned_machines
        for stored_file in _machine_stored_files(machine)
    ]

    contributed_samples = list(
        MachineAudioSample.objects.filter(user=user)
        .exclude(machine__user=user)
        .select_related("machine")
    )
    stored_files.extend(sample.audio for sample in contributed_samples)

    user_analyses = list(
        MachineAudioAnalysis.objects.filter(user=user)
        .exclude(machine__user=user)
    )
    stored_files.extend(analysis.audio for analysis in user_analyses)

    profile = UserProfile.objects.filter(user=user).first()
    if profile and profile.profile_picture:
        stored_files.append(profile.profile_picture)

    affected_machine_ids = {
        sample.machine_id for sample in contributed_samples
    }

    with transaction.atomic():
        for machine_id in affected_machine_ids:
            MachineProfile.objects.filter(pk=machine_id).update(
                audio_revision=F("audio_revision") + 1
            )
        user.delete()

    _delete_stored_files(stored_files)
