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
VALIDATION_FRACTION = 0.2
EARLY_STOPPING_PATIENCE = 10
SHUFFLE_BUFFER_SIZE = 32
MAX_IN_MEMORY_TRAINING_BYTES = 16 * 1024 * 1024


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
    features = np.lib.format.open_memmap(
        arguments.output,
        mode="w+",
        dtype=np.float32,
        shape=(len(arguments.inputs), MEL_BANDS, FRAME_COUNT, 1),
    )
    for index, audio_path in enumerate(arguments.inputs):
        try:
            features[index] = extract_log_mel(audio_path)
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

    features.flush()
    del features
    _emit({"type": "complete"})
    return 0


def _train_model(arguments):
    import tensorflow as tf

    features = np.load(
        arguments.features,
        mmap_mode="r",
        allow_pickle=False,
    )
    labels = np.load(arguments.labels, allow_pickle=False)
    if features.shape[0] != len(labels):
        raise ValueError("Feature and label counts do not match.")

    all_indices = np.arange(len(labels))
    rng = np.random.default_rng(42)
    training_indices = []
    validation_indices = []
    for label in (0, 1):
        class_indices = all_indices[labels == label]
        if len(class_indices) < 2:
            raise ValueError(
                "Training requires at least two samples from each class."
            )
        rng.shuffle(class_indices)
        validation_count = max(
            1,
            int(np.ceil(len(class_indices) * VALIDATION_FRACTION)),
        )
        validation_indices.extend(class_indices[:validation_count])
        training_indices.extend(class_indices[validation_count:])

    training_indices = np.asarray(training_indices, dtype=np.int64)
    validation_indices = np.asarray(validation_indices, dtype=np.int64)
    rng.shuffle(training_indices)
    rng.shuffle(validation_indices)

    classifier = create_classifier()
    batch_size = min(arguments.batch_size, len(training_indices))
    steps_per_epoch = (
        len(training_indices) + batch_size - 1
    ) // batch_size
    validation_steps = (
        len(validation_indices) + batch_size - 1
    ) // batch_size
    total_batches = arguments.epochs * steps_per_epoch
    current_epoch = {"index": 0}

    def sample_weights_for(indices):
        class_counts = np.bincount(
            labels[indices].astype(np.int64),
            minlength=2,
        )
        class_weights = {
            label: len(indices) / (2.0 * class_counts[label])
            for label in (0, 1)
        }
        return np.asarray(
            [class_weights[int(label)] for label in labels],
            dtype=np.float32,
        )

    training_weights = sample_weights_for(training_indices)
    all_sample_weights = sample_weights_for(all_indices)

    feature_spec = tf.TensorSpec(
        shape=(MEL_BANDS, FRAME_COUNT, 1),
        dtype=tf.float32,
    )
    label_spec = tf.TensorSpec(shape=(), dtype=tf.float32)
    weight_spec = tf.TensorSpec(shape=(), dtype=tf.float32)

    def make_dataset(indices, sample_weights=None):
        def rows():
            for index in indices:
                feature = np.array(features[index], dtype=np.float32, copy=True)
                label = np.float32(labels[index])
                if sample_weights is not None:
                    yield feature, label, sample_weights[index]
                    continue
                yield feature, label

        output_signature = (
            (feature_spec, label_spec, weight_spec)
            if sample_weights is not None
            else (feature_spec, label_spec)
        )
        dataset = tf.data.Dataset.from_generator(
            rows,
            output_signature=output_signature,
        )
        if sample_weights is not None:
            dataset = dataset.shuffle(
                min(len(indices), SHUFFLE_BUFFER_SIZE),
                seed=42,
                reshuffle_each_iteration=True,
            )
        return dataset.batch(batch_size).prefetch(1)

    use_in_memory_training = features.nbytes <= MAX_IN_MEMORY_TRAINING_BYTES
    if use_in_memory_training:
        training_features = np.asarray(features[training_indices])
        validation_features = np.asarray(features[validation_indices])
    else:
        training_dataset = make_dataset(training_indices, training_weights)
        validation_dataset = make_dataset(validation_indices)

    def report_epoch_start(epoch, logs):
        current_epoch["index"] = epoch
        _emit({
            "type": "progress",
            "progress": 32 + int(
                38 * epoch * steps_per_epoch / total_batches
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
            "progress": 32 + int(38 * completed_batches / total_batches),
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
    callbacks = [
        tf.keras.callbacks.LambdaCallback(
            on_epoch_begin=report_epoch_start,
            on_train_batch_end=report_batch_end,
            on_epoch_end=lambda epoch, logs: _emit({
                "type": "progress",
                "progress": 32 + int(
                    38 * (epoch + 1) * steps_per_epoch / total_batches
                ),
                "message": (
                    f"Training CNN — completed epoch {epoch + 1} of "
                    f"{arguments.epochs}…"
                ),
            }),
        ),
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss",
            patience=EARLY_STOPPING_PATIENCE,
            restore_best_weights=True,
        ),
    ]
    if use_in_memory_training:
        validation_history = classifier.fit(
            training_features,
            labels[training_indices],
            sample_weight=training_weights[training_indices],
            epochs=arguments.epochs,
            batch_size=batch_size,
            shuffle=True,
            validation_data=(
                validation_features,
                labels[validation_indices],
            ),
            callbacks=callbacks,
            verbose=0,
        )
    else:
        validation_history = classifier.fit(
            training_dataset,
            epochs=arguments.epochs,
            steps_per_epoch=steps_per_epoch,
            validation_data=validation_dataset,
            validation_steps=validation_steps,
            verbose=0,
            callbacks=callbacks,
        )
    selected_epochs = int(np.argmin(validation_history.history["val_loss"])) + 1

    classifier = create_classifier()
    final_steps = (len(all_indices) + batch_size - 1) // batch_size
    final_total_batches = selected_epochs * final_steps
    final_epoch = {"index": 0}

    def report_final_training_progress(batch, logs):
        completed_batches = (
            final_epoch["index"] * final_steps
            + min(batch + 1, final_steps)
        )
        _emit({
            "type": "progress",
            "progress": 72 + int(
                18 * completed_batches / final_total_batches
            ),
            "message": (
                f"Final training — epoch {final_epoch['index'] + 1} of "
                f"{selected_epochs}, batch {min(batch + 1, final_steps)} "
                f"of {final_steps}…"
            ),
        })

    final_training_callback = tf.keras.callbacks.LambdaCallback(
        on_epoch_begin=lambda epoch, logs: final_epoch.update(index=epoch),
        on_train_batch_end=report_final_training_progress,
    )
    _emit({
        "type": "progress",
        "progress": 71,
        "message": (
            f"Validation complete. Training on all {len(all_indices)} "
            f"labeled recordings for {selected_epochs} epochs…"
        ),
    })
    if use_in_memory_training:
        classifier.fit(
            np.asarray(features),
            labels,
            sample_weight=all_sample_weights,
            epochs=selected_epochs,
            batch_size=batch_size,
            shuffle=True,
            verbose=0,
            callbacks=[final_training_callback],
        )
    else:
        classifier.fit(
            make_dataset(all_indices, all_sample_weights),
            epochs=selected_epochs,
            steps_per_epoch=final_steps,
            verbose=0,
            callbacks=[final_training_callback],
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
