from pathlib import Path
import shutil
import tempfile

from django.db import IntegrityError, transaction
import numpy as np

from .models import MachineAudioModel, MachineProfile


SAMPLE_RATE = 22050
MEL_BANDS = 64
FRAME_COUNT = 256
MAX_CLIP_SECONDS = 6
MIN_SAMPLES_PER_CLASS = 5
TRAINING_EPOCHS = 10
TRAINING_BATCH_SIZE = 2


class AudioProcessingError(ValueError):
    pass


class InsufficientTrainingData(ValueError):
    pass


def extract_log_mel(audio_path):
    import audioread
    import librosa
    import soundfile

    try:
        samples, _ = librosa.load(
            str(audio_path),
            sr=SAMPLE_RATE,
            mono=True,
        )
    except (
        audioread.NoBackendError,
        soundfile.LibsndfileError,
        ValueError,
        RuntimeError,
        OSError,
    ) as exc:
        raise AudioProcessingError(
            "This audio could not be decoded. Try a WAV, MP3, OGG, WEBM, M4A or FLAC recording."
        ) from exc

    if samples.size == 0:
        raise AudioProcessingError("The audio recording is empty.")
    if float(np.max(np.abs(samples))) < 1e-4:
        raise AudioProcessingError(
            "The recording is silent or too quiet. Record closer to the machine."
        )

    samples, _ = librosa.effects.trim(samples, top_db=35)
    if samples.size < SAMPLE_RATE * 0.75:
        raise AudioProcessingError(
            "The recording is too short or too quiet. Record at least one second of machine sound."
        )

    samples = samples[:SAMPLE_RATE * MAX_CLIP_SECONDS]
    mel = librosa.feature.melspectrogram(
        y=samples,
        sr=SAMPLE_RATE,
        n_fft=2048,
        hop_length=512,
        n_mels=MEL_BANDS,
        fmin=40,
        fmax=10000,
    )
    decibels = librosa.power_to_db(mel, ref=np.max, top_db=80)

    # Reduce persistent low-level energy separately in each frequency band.
    floor = np.percentile(decibels, 20, axis=1, keepdims=True)
    denoised = np.maximum(decibels - floor, 0.0) / 80.0
    denoised = denoised.astype(np.float32)

    if denoised.shape[1] < FRAME_COUNT:
        denoised = np.pad(
            denoised,
            ((0, 0), (0, FRAME_COUNT - denoised.shape[1])),
        )
    else:
        denoised = denoised[:, :FRAME_COUNT]

    return denoised[..., np.newaxis]


def _create_classifier():
    import tensorflow as tf

    tf.keras.utils.set_random_seed(42)
    model = tf.keras.Sequential([
        tf.keras.layers.Input(shape=(MEL_BANDS, FRAME_COUNT, 1)),
        tf.keras.layers.AveragePooling2D(pool_size=2),
        tf.keras.layers.Conv2D(8, 3, padding="same", activation="relu"),
        tf.keras.layers.MaxPooling2D(),
        tf.keras.layers.Conv2D(16, 3, padding="same", activation="relu"),
        tf.keras.layers.MaxPooling2D(),
        tf.keras.layers.Conv2D(32, 3, padding="same", activation="relu"),
        tf.keras.layers.GlobalAveragePooling2D(),
        tf.keras.layers.Dense(16, activation="relu"),
        tf.keras.layers.Dropout(0.25),
        tf.keras.layers.Dense(1, activation="sigmoid"),
    ])
    model.compile(
        optimizer="adam",
        loss="binary_crossentropy",
        metrics=["accuracy"],
    )
    return model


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

    feature_rows = []
    training_samples = normal_samples + abnormal_samples
    for index, sample in enumerate(training_samples, start=1):
        try:
            with tempfile.TemporaryDirectory() as temporary_directory:
                audio_path = (
                    Path(temporary_directory)
                    / f"reference{Path(sample.audio.name).suffix}"
                )
                with sample.audio.open("rb") as source, audio_path.open("wb") as target:
                    shutil.copyfileobj(source, target)
                feature_rows.append(extract_log_mel(audio_path))
        except (AudioProcessingError, OSError) as error:
            filename = Path(sample.audio.name).name
            if isinstance(error, AudioProcessingError):
                reason = str(error)
            else:
                reason = (
                    "the stored file could not be found. Remove this recording "
                    "and upload it again."
                )
            raise AudioProcessingError(
                f"Reference recording '{filename}' could not be processed: {reason}"
            ) from error
        report_progress(
            5 + int(20 * index / len(training_samples)),
            f"Processing reference recording {index} of {len(training_samples)}…",
        )
    features = np.stack(feature_rows)
    del feature_rows
    labels = np.asarray(
        [0] * len(normal_samples) + [1] * len(abnormal_samples),
        dtype=np.float32,
    )

    report_progress(30, "Building the CNN classifier…")
    classifier = _create_classifier()
    callbacks = []
    batch_size = min(TRAINING_BATCH_SIZE, len(labels))
    if progress_callback is not None:
        import tensorflow as tf

        steps_per_epoch = (len(labels) + batch_size - 1) // batch_size
        total_batches = TRAINING_EPOCHS * steps_per_epoch
        current_epoch = {"index": 0}

        def report_epoch_start(epoch, logs):
            current_epoch["index"] = epoch
            report_progress(
                32 + int(58 * epoch * steps_per_epoch / total_batches),
                f"Training CNN — starting epoch {epoch + 1} of "
                f"{TRAINING_EPOCHS}…",
            )

        def report_batch_end(batch, logs):
            completed_batches = (
                current_epoch["index"] * steps_per_epoch
                + min(batch + 1, steps_per_epoch)
            )
            report_progress(
                32 + int(58 * completed_batches / total_batches),
                f"Training CNN — epoch {current_epoch['index'] + 1} of "
                f"{TRAINING_EPOCHS}, batch "
                f"{min(batch + 1, steps_per_epoch)} of {steps_per_epoch}…",
            )

        callbacks.append(tf.keras.callbacks.LambdaCallback(
            on_train_begin=lambda logs: report_progress(
                31,
                "CNN ready. Starting model training…",
            ),
            on_epoch_begin=report_epoch_start,
            on_train_batch_end=report_batch_end,
            on_epoch_end=lambda epoch, logs: report_progress(
                32 + int(
                    58 * (epoch + 1) * steps_per_epoch / total_batches
                ),
                f"Training CNN — completed epoch {epoch + 1} of "
                f"{TRAINING_EPOCHS}…",
            ),
        ))
    classifier.fit(
        features,
        labels,
        epochs=TRAINING_EPOCHS,
        batch_size=batch_size,
        shuffle=True,
        verbose=0,
        callbacks=callbacks,
    )

    report_progress(92, "Saving the trained model…")
    with tempfile.TemporaryDirectory() as temporary_directory:
        model_path = Path(temporary_directory) / "classifier.keras"
        classifier.save(model_path)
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
    import tensorflow as tf
    from django.core.files.uploadedfile import UploadedFile

    with tempfile.TemporaryDirectory() as temporary_directory:
        audio_path = Path(temporary_directory) / "recording"
        model_path = Path(temporary_directory) / "classifier.keras"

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

        features = extract_log_mel(audio_path)
        classifier = tf.keras.models.load_model(model_path)

    abnormal_score = float(classifier.predict(features[np.newaxis, ...], verbose=0)[0][0])
    abnormal_score = min(max(abnormal_score, 0.0), 1.0)
    normal_score = 1.0 - abnormal_score
    prediction = "abnormal" if abnormal_score >= 0.5 else "normal"
    return prediction, normal_score, abnormal_score
