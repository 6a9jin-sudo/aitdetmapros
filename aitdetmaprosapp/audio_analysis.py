import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from django.db import IntegrityError, transaction
import numpy as np

from .models import (
    CURRENT_AUDIO_CLASSIFIER_REVISION,
    MachineAudioModel,
    MachineProfile,
)
from .audio_worker import (
    AudioProcessingError,
    FRAME_COUNT,
    MEL_BANDS,
    create_classifier,
    extract_log_mel,
)


MIN_SAMPLES_PER_CLASS = 5
TRAINING_EPOCHS = 80
TRAINING_BATCH_SIZE = 2


class InsufficientTrainingData(ValueError):
    pass


class AudioWorkerInputError(AudioProcessingError):
    def __init__(self, index, message):
        super().__init__(message)
        self.index = index


def _run_audio_worker(arguments, progress_callback=None):
    project_root = Path(__file__).resolve().parent.parent
    process = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "aitdetmaprosapp.audio_worker",
            *map(str, arguments),
        ],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    messages = []
    worker_error = None
    unexpected_output = []
    output_closed = False

    try:
        for line in process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                unexpected_output.append(line.rstrip())
                continue

            if message.get("type") in {"audio_progress", "progress"}:
                if progress_callback is not None:
                    progress_callback(message)
            elif message.get("type") == "audio_error":
                worker_error = message
            else:
                messages.append(message)
        output_closed = True
    finally:
        if not output_closed and process.poll() is None:
            process.kill()
        process.wait()
        stderr = process.stderr.read()
        process.stdout.close()
        process.stderr.close()

    if process.returncode:
        if worker_error is not None:
            raise AudioWorkerInputError(
                worker_error["index"],
                worker_error["message"],
            )
        details = stderr.strip() or "\n".join(unexpected_output).strip()
        raise RuntimeError(
            f"Audio worker failed with exit code {process.returncode}."
            + (f" {details}" if details else "")
        )
    if unexpected_output:
        raise RuntimeError(
            "Audio worker returned unexpected output: "
            + "\n".join(unexpected_output)
        )
    return messages


def _create_classifier():
    return create_classifier()


def train_machine_model(machine: MachineProfile, progress_callback=None):
    def report_progress(progress, message):
        if progress_callback is not None:
            progress_callback({
                "progress": progress,
                "message": message,
            })

    training_revision = machine.audio_revision
    samples = list(machine.audio_samples.all())
    normal_samples = [sample for sample in samples if sample.label == "normal"]
    abnormal_samples = [sample for sample in samples if sample.label == "abnormal"]

    if (
        len(normal_samples) < MIN_SAMPLES_PER_CLASS
        or len(abnormal_samples) < MIN_SAMPLES_PER_CLASS
    ):
        raise InsufficientTrainingData(
            f"Add at least {MIN_SAMPLES_PER_CLASS} normal and "
            f"{MIN_SAMPLES_PER_CLASS} abnormal recordings before training."
        )

    training_samples = normal_samples + abnormal_samples
    with tempfile.TemporaryDirectory() as temporary_directory:
        temporary_path = Path(temporary_directory)
        audio_paths = []
        for index, sample in enumerate(training_samples, start=1):
            audio_path = temporary_path / (
                f"reference-{index}{Path(sample.audio.name).suffix}"
            )
            try:
                with sample.audio.open("rb") as source, audio_path.open("wb") as target:
                    shutil.copyfileobj(source, target)
            except OSError as error:
                filename = Path(sample.audio.name).name
                raise AudioProcessingError(
                    f"Reference recording '{filename}' could not be found. "
                    "Remove this recording and upload it again."
                ) from error
            audio_paths.append(audio_path)
            report_progress(
                5 + int(10 * index / len(training_samples)),
                f"Preparing reference recording {index} of "
                f"{len(training_samples)}…",
            )

        features_path = temporary_path / "features.npy"

        def report_feature_progress(update):
            completed = update["processed"]
            total = update["total"]
            report_progress(
                15 + int(10 * completed / total),
                f"Processing reference recording {completed} of {total}…",
            )

        try:
            feature_messages = _run_audio_worker(
                [
                    "extract",
                    "--output",
                    str(features_path),
                    "--inputs",
                    *map(str, audio_paths),
                ],
                progress_callback=report_feature_progress,
            )
        except AudioWorkerInputError as error:
            sample = training_samples[error.index]
            filename = Path(sample.audio.name).name
            raise AudioProcessingError(
                f"Reference recording '{filename}' could not be processed: "
                f"{error}"
            ) from error
        if not any(
            message.get("type") == "complete"
            for message in feature_messages
        ):
            raise RuntimeError("Audio feature worker did not finish successfully.")

        labels = np.asarray(
            [0] * len(normal_samples) + [1] * len(abnormal_samples),
            dtype=np.float32,
        )
        labels_path = temporary_path / "labels.npy"
        np.save(labels_path, labels, allow_pickle=False)
        model_path = temporary_path / "classifier.keras"

        report_progress(30, "Building the CNN classifier…")

        def report_worker_progress(update):
            report_progress(update["progress"], update["message"])

        training_messages = _run_audio_worker([
            "train",
            "--features",
            str(features_path),
            "--labels",
            str(labels_path),
            "--model",
            str(model_path),
            "--epochs",
            str(TRAINING_EPOCHS),
            "--batch-size",
            str(TRAINING_BATCH_SIZE),
        ], progress_callback=report_worker_progress)
        if not any(
            message.get("type") == "complete"
            for message in training_messages
        ):
            raise RuntimeError("CNN worker did not finish successfully.")
        model_artifact = model_path.read_bytes()

    from django.core.files.base import ContentFile

    while True:
        version = None
        try:
            with transaction.atomic():
                locked_machine = MachineProfile.objects.select_for_update().get(
                    pk=machine.pk,
                )
                if locked_machine.audio_revision != training_revision:
                    raise AudioProcessingError(
                        "Reference recordings changed during training. Train the model again."
                    )
                latest = locked_machine.audio_models.order_by("-version").first()
                version = latest.version + 1 if latest else 1
                trained_model = MachineAudioModel(
                    machine=locked_machine,
                    version=version,
                    audio_revision=training_revision,
                    classifier_revision=CURRENT_AUDIO_CLASSIFIER_REVISION,
                    normal_sample_count=len(normal_samples),
                    abnormal_sample_count=len(abnormal_samples),
                )
                trained_model.save(force_insert=True)
                trained_model.model_file.save(
                    f"machine-{machine.pk}-v{version}.keras",
                    ContentFile(model_artifact),
                    save=True,
                )
            report_progress(98, "Model saved. Finalizing training…")
            return trained_model
        except IntegrityError:
            if (
                version is None
                or not machine.audio_models.filter(version=version).exists()
            ):
                raise


def predict_audio(trained_model: MachineAudioModel, audio_field):
    from django.core.files.uploadedfile import UploadedFile

    with tempfile.TemporaryDirectory() as temporary_directory:
        audio_path = Path(temporary_directory) / "recording"
        model_path = Path(temporary_directory) / "classifier.keras"
        features_path = Path(temporary_directory) / "features.npy"

        with audio_path.open("wb") as target:
            if isinstance(audio_field, UploadedFile):
                position = audio_field.tell()
                try:
                    audio_field.seek(0)
                    shutil.copyfileobj(audio_field, target)
                finally:
                    audio_field.seek(position)
            else:
                with audio_field.open("rb") as source:
                    shutil.copyfileobj(source, target)
        with trained_model.model_file.open("rb") as source, model_path.open("wb") as target:
            shutil.copyfileobj(source, target)

        feature_messages = _run_audio_worker([
            "extract",
            "--output",
            str(features_path),
            "--inputs",
            str(audio_path),
        ])
        if not any(
            message.get("type") == "complete"
            for message in feature_messages
        ):
            raise RuntimeError("Audio feature worker did not finish successfully.")
        prediction_messages = _run_audio_worker([
            "predict",
            "--features",
            str(features_path),
            "--model",
            str(model_path),
        ])
        prediction_result = next(
            (
                message
                for message in prediction_messages
                if message.get("type") == "prediction"
            ),
            None,
        )
        if prediction_result is None:
            raise RuntimeError("CNN worker did not return a prediction.")

    abnormal_score = float(prediction_result["abnormal_score"])
    if not np.isfinite(abnormal_score):
        raise RuntimeError("CNN worker returned an invalid prediction score.")
    abnormal_score = min(max(abnormal_score, 0.01), 0.99)
    normal_score = 1.0 - abnormal_score
    prediction = "abnormal" if abnormal_score >= 0.5 else "normal"
    return prediction, normal_score, abnormal_score
