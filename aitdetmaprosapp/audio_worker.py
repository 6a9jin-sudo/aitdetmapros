import argparse
import json
import os
import sys

import numpy as np


os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

SAMPLE_RATE = 22050
MEL_BANDS = 64
FRAME_COUNT = 256
MAX_CLIP_SECONDS = 6


class AudioProcessingError(ValueError):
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


def create_classifier():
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


def _emit(message):
    print(json.dumps(message, separators=(",", ":")), flush=True)


def _extract_features(arguments):
    feature_rows = []
    for index, audio_path in enumerate(arguments.inputs):
        try:
            feature_rows.append(extract_log_mel(audio_path))
        except AudioProcessingError as error:
            _emit({
                "type": "audio_error",
                "index": index,
                "message": str(error),
            })
            return 2
        _emit({
            "type": "audio_progress",
            "processed": index + 1,
            "total": len(arguments.inputs),
        })

    np.save(arguments.output, np.stack(feature_rows), allow_pickle=False)
    _emit({"type": "complete"})
    return 0


def _train_model(arguments):
    import tensorflow as tf

    features = np.load(arguments.features, allow_pickle=False)
    labels = np.load(arguments.labels, allow_pickle=False)
    classifier = create_classifier()
    batch_size = min(arguments.batch_size, len(labels))
    steps_per_epoch = (len(labels) + batch_size - 1) // batch_size
    total_batches = arguments.epochs * steps_per_epoch
    current_epoch = {"index": 0}

    def report_epoch_start(epoch, logs):
        current_epoch["index"] = epoch
        _emit({
            "type": "progress",
            "progress": 32 + int(
                58 * epoch * steps_per_epoch / total_batches
            ),
            "message": (
                f"Training CNN — starting epoch {epoch + 1} of "
                f"{arguments.epochs}…"
            ),
        })

    def report_batch_end(batch, logs):
        completed_batches = (
            current_epoch["index"] * steps_per_epoch
            + min(batch + 1, steps_per_epoch)
        )
        _emit({
            "type": "progress",
            "progress": 32 + int(58 * completed_batches / total_batches),
            "message": (
                f"Training CNN — epoch {current_epoch['index'] + 1} of "
                f"{arguments.epochs}, batch "
                f"{min(batch + 1, steps_per_epoch)} of {steps_per_epoch}…"
            ),
        })

    _emit({
        "type": "progress",
        "progress": 31,
        "message": "CNN ready. Starting model training…",
    })
    callbacks = [tf.keras.callbacks.LambdaCallback(
        on_epoch_begin=report_epoch_start,
        on_train_batch_end=report_batch_end,
        on_epoch_end=lambda epoch, logs: _emit({
            "type": "progress",
            "progress": 32 + int(
                58 * (epoch + 1) * steps_per_epoch / total_batches
            ),
            "message": (
                f"Training CNN — completed epoch {epoch + 1} of "
                f"{arguments.epochs}…"
            ),
        }),
    )]
    classifier.fit(
        features,
        labels,
        epochs=arguments.epochs,
        batch_size=batch_size,
        shuffle=True,
        verbose=0,
        callbacks=callbacks,
    )
    _emit({
        "type": "progress",
        "progress": 92,
        "message": "Saving the trained model…",
    })
    classifier.save(arguments.model)
    _emit({"type": "complete"})
    return 0


def _predict(arguments):
    import tensorflow as tf

    features = np.load(arguments.features, allow_pickle=False)
    classifier = tf.keras.models.load_model(arguments.model)
    abnormal_score = float(
        classifier.predict(features, verbose=0)[0][0]
    )
    _emit({
        "type": "prediction",
        "abnormal_score": abnormal_score,
    })
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    extract_parser = commands.add_parser("extract")
    extract_parser.add_argument("--output", required=True)
    extract_parser.add_argument("--inputs", nargs="+", required=True)

    train_parser = commands.add_parser("train")
    train_parser.add_argument("--features", required=True)
    train_parser.add_argument("--labels", required=True)
    train_parser.add_argument("--model", required=True)
    train_parser.add_argument("--epochs", type=int, required=True)
    train_parser.add_argument("--batch-size", type=int, required=True)

    predict_parser = commands.add_parser("predict")
    predict_parser.add_argument("--features", required=True)
    predict_parser.add_argument("--model", required=True)

    arguments = parser.parse_args(argv)
    if arguments.command == "extract":
        return _extract_features(arguments)
    if arguments.command == "train":
        return _train_model(arguments)
    return _predict(arguments)


if __name__ == "__main__":
    sys.exit(main())
