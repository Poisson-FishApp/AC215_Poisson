#!/usr/bin/env python

# -- IMPORTS ----------------------------------------------
import argparse
import decimal
import json
import os
import time

import cv2
import matplotlib
import numpy as np
import pandas as pd
from google.cloud import storage

matplotlib.use("Agg")  # -----------> do not display plots inside container
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt

# Tensorflow
import tensorflow as tf

# Tensorflow Hub
import wandb
from sklearn.metrics import classification_report, confusion_matrix

# sklearn
from tensorflow import keras
from tensorflow.keras.utils import to_categorical

# from wandb.keras import WandbCallback  # Import WandbCallback
from wandb.integration.keras import WandbMetricsLogger

# -- CONFIG -----------------------------------------------
PROJECT_ID = "ac215-poisson"
BUCKET = "poisson-app"
MODEL_OUTPUT_PREFIX = os.environ.get("MODEL_OUTPUT_PREFIX", "models")  # new folder for experiments
DATA_DIR = os.environ.get("DATA_DIR", "/mnt/data")  # where gcsfuse mounts the bucket
DATASET_ROOT = os.environ.get("DATASET_ROOT", os.path.join(DATA_DIR, "combined"))
# With --use-gcsfuse false: a local copy of the dataset (labels.json, manifest.csv, images/),
# bind-mounted from src/cnn-training/data, so images aren't read from the bucket on every run
LOCAL_DATA_DIR = os.environ.get("LOCAL_DATA_DIR", "/app/data")

EXPERIMENTS_DIR = os.environ.get("EXPERIMENTS_DIR", "experiments")

FIGS_DIR = "./figs"

WANDB_PROJECT = os.environ.get("WANDB_PROJECT", "poisson-fishapp")
WANDB_SECRETS = os.environ.get(
    "WANDB_SECRETS", "../../../secrets/wandb.txt"
)  # Only used if WANDB_API_KEY is not set in the environment

IMAGE_SIZE = 224
NUM_CHANNELS = 3
BATCH_SIZE = 32
EPOCHS = 15
LR = 1e-3
OPTIMIZER = "Adam"
LOSS_FUNC = "categorical_crossentropy"
METRICS = ["accuracy"]
BASE_ARCHITECTURE = "MobileNetV2"
# The model's input contract (what cnn-deploy must feed it). The model itself then
# rescales [0, 1] to the [-1, 1] range MobileNetV2's ImageNet weights were trained on
# (see build_mobilenet_model), so that step can't be forgotten at inference time.
PREPROCESSING = (
    "RGB JPEG decoded, resize_with_pad to 224x224, pixels divided by 255 -> [0, 1]; "
    "the model rescales to [-1, 1] internally (MobileNetV2 preprocess_input)"
)

TRAIN_PHASE = "head_only"
if TRAIN_PHASE == "head_only":
    TRAIN_BASE = False
elif TRAIN_PHASE == "finetuning":
    TRAIN_BASE = True
else:
    raise ValueError("Training phase must be eiher 'head_only' or 'finetuning'")


# -- HELPERS ----------------------------------------------


def compute_dataset_metrics(data_list):  # *** ADD OUTDIR AND ENCODE TO JSON
    """
    Compute metrics for dataset (EDA).
    """
    data_list_with_metrics = []
    for item in data_list:
        # Read image
        image = cv2.imread(item[1])
        data_list_with_metrics.append(
            (item[0], item[1], image.shape[0], image.shape[1], image.nbytes / (1024 * 1024.0))
        )

    # Build a dataframe
    data_list_with_metrics = np.asarray(data_list_with_metrics)
    dataset_df = pd.DataFrame(
        {
            "label": data_list_with_metrics[:, 0],
            "path": data_list_with_metrics[:, 1],
            "height": data_list_with_metrics[:, 2],
            "width": data_list_with_metrics[:, 3],
            "size": data_list_with_metrics[:, 4],
        }
    )

    dataset_df["height"] = dataset_df["height"].astype(int)
    dataset_df["width"] = dataset_df["width"].astype(int)
    dataset_df["size"] = dataset_df["size"].astype(float)

    value_counts = dataset_df["label"].value_counts()
    height_details = dataset_df["height"].describe()
    width_details = dataset_df["width"].describe()

    print("Dataset Metrics:")
    print("----------------")
    print("Label Counts:")
    print(value_counts)
    print("Image Width:")
    print("Min:", width_details["min"], " Max:", width_details["max"])
    print("Image Height:")
    print("Min:", height_details["min"], " Max:", height_details["max"])
    print("Size in memory:", round(dataset_df["size"].sum(), 2), "MB")


class JsonEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, np.integer):
            return int(obj)
        elif isinstance(obj, np.floating):
            return float(obj)
        elif isinstance(obj, decimal.Decimal):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        else:
            return super().default(obj)


def count_params(weights):
    return int(sum(int(np.prod(w.shape)) for w in weights))


experiment_name = None


def create_experiment():
    """
    Create a local experiment folder: <EXPERIMENTS_DIR>/experiment_<timestamp>
    """
    global experiment_name
    experiment_name = os.path.join(EXPERIMENTS_DIR, "experiment_" + str(int(time.time())))
    os.makedirs(experiment_name, exist_ok=True)


def gcs_destination():
    """
    Where this experiment will live in the bucket (a NEW folder per experiment).
    """
    return f"gs://{BUCKET}/{MODEL_OUTPUT_PREFIX}/{os.path.basename(experiment_name)}"


def save_data_details(data_details):
    with open(os.path.join(experiment_name, "data_details.json"), "w") as json_file:
        json_file.write(json.dumps(data_details, cls=JsonEncoder, indent=2))


def upload_experiment(data_details):
    """
    - Push the local experiment folder to the same bucket the data came from, under <MODEL_OUTPUT_PREFIX>/<experiment_folder>/
    - Uses the storage client (not the read-only FUSE mount), so credentials need write access to the bucket's objects.
    """
    save_data_details(data_details)

    storage_client = storage.Client(project=PROJECT_ID)
    bucket = storage_client.bucket(BUCKET)
    dest_prefix = f"{MODEL_OUTPUT_PREFIX}/{os.path.basename(experiment_name)}"
    for file_path in sorted(Path(experiment_name).rglob("*")):
        if not file_path.is_file():
            continue
        blob_name = f"{dest_prefix}/{file_path.relative_to(experiment_name).as_posix()}"
        print(f"uploading {file_path} -> gs://{BUCKET}/{blob_name}")
        bucket.blob(blob_name).upload_from_filename(str(file_path))

    print("Experiment uploaded to", gcs_destination())


def save_model(model, model_name="model01"):
    # Save the entire model (structure + weights)
    # print(experiment_name, model_name)
    model.save(os.path.join(experiment_name, model_name + ".keras"))

    # Save only the weights
    model.save_weights(os.path.join(experiment_name, model_name + ".weights.h5"))

    # Save the structure only
    model_json = model.to_json()
    with open(os.path.join(experiment_name, model_name + ".json"), "w") as json_file:
        json_file.write(model_json)


def get_model_size(model_name="model01"):
    model_size = os.stat(os.path.join(experiment_name, model_name + ".keras")).st_size
    return model_size


# def append_training_history(new_history, prev_history):
#     return {k: list(prev_history.get(k, [])) + list(v) for k, v in new_history.items()}


# def load_previous(name):
#     model = keras.models.load_model(os.path.join(PREV_EXPERIMENT, name + ".keras"))
#     with open(os.path.join(PREV_EXPERIMENT, name + "_train_history.json")) as f:
#         history = json.load(f)
#     with open(os.path.join(PREV_EXPERIMENT, name + "_model_metrics.json")) as f:
#         metrics = json.load(f)
#     return model, history, metrics


def evaluate_save_model(
    model, test_data, model_train_history, execution_time, learning_rate, batch_size, epochs, optimizer, save=True
):

    # Get the number of epochs the training was run for
    num_epochs = len(model_train_history["loss"])

    # Plot training results
    # marker="o": a line needs 2+ points, so without markers a 1-epoch run plots nothing
    epochs_x = np.arange(1, num_epochs + 1)
    fig = plt.figure(figsize=(15, 5))
    axs = fig.add_subplot(1, 2, 1)
    axs.set_title("Loss")
    # Plot all metrics
    for metric in ["loss", "val_loss"]:
        axs.plot(epochs_x, model_train_history[metric], marker="o", label=metric)
    axs.set_xlabel("epoch")
    axs.xaxis.get_major_locator().set_params(integer=True)
    axs.legend()

    axs = fig.add_subplot(1, 2, 2)
    axs.set_title("Accuracy")
    # Plot all metrics
    for metric in ["accuracy", "val_accuracy"]:
        axs.plot(epochs_x, model_train_history[metric], marker="o", label=metric)
    axs.set_xlabel("epoch")
    axs.xaxis.get_major_locator().set_params(integer=True)
    axs.legend()

    # Saved next to the model so it is uploaded with it
    fig.savefig(os.path.join(experiment_name, model.name + "_train_results.png"), bbox_inches="tight")
    plt.close(fig)

    # Evaluate on test data
    evaluation_results = model.evaluate(test_data, verbose=2)
    print(evaluation_results)

    metrics = None
    if save:
        # Save model
        save_model(model, model_name=model.name)
        model_size = get_model_size(model_name=model.name)

        # Save model history
        with open(os.path.join(experiment_name, model.name + "_train_history.json"), "w") as json_file:
            json_file.write(json.dumps(model_train_history, cls=JsonEncoder))

        # Save model metrics
        metrics = {
            "trainable_parameters": count_params(model.trainable_weights),
            "non_trainable_parameters": count_params(model.non_trainable_weights),
            "execution_time": execution_time,
            "loss": evaluation_results[0],
            "accuracy": evaluation_results[1],
            "model_size": model_size,
            "learning_rate": learning_rate,
            "batch_size": batch_size,
            "epochs": epochs,
            "optimizer": type(optimizer).__name__,
        }
        with open(os.path.join(experiment_name, model.name + "_model_metrics.json"), "w") as json_file:
            json_file.write(json.dumps(metrics, cls=JsonEncoder))

    return evaluation_results, metrics


# -- PIPELINE --------------------------------------------
def select_data_source(args):
    """
    Point DATASET_ROOT at the gcsfuse mount (default) or at the local copy (--use-gcsfuse false).
    entrypoint.sh reads the same flag and skips the mount.
    """
    global DATASET_ROOT
    if args.use_gcsfuse == "false":
        DATASET_ROOT = LOCAL_DATA_DIR
    print(
        f"Reading the dataset from {DATASET_ROOT} ({'gcsfuse mount' if args.use_gcsfuse == 'true' else 'local copy'})"
    )


def _get_metadata():
    if not os.path.isdir(DATASET_ROOT) or not os.path.exists(os.path.join(DATASET_ROOT, "labels.json")):
        if DATASET_ROOT == LOCAL_DATA_DIR:
            raise FileNotFoundError(
                f"No dataset at '{LOCAL_DATA_DIR}' (--use-gcsfuse false). Download gs://{BUCKET}/combined into "
                "src/cnn-training/data/ (see the README) and mount it at LOCAL_DATA_DIR."
            )
        raise FileNotFoundError(
            f"DATASET_ROOT '{DATASET_ROOT}' not found. Is the bucket mounted at DATA_DIR='{DATA_DIR}'? "
            "Check GCS_BUCKET, credentials, and DATASET_ROOT."
        )
    with open(os.path.join(DATASET_ROOT, "labels.json")) as f:
        labels = json.load(f)
    manifest = pd.read_csv(os.path.join(DATASET_ROOT, "manifest.csv"))
    return manifest, labels


def _create_lookups(labels: dict, key: str = "class_to_idx"):
    """
    Create label index for easy lookup
    """
    l2i = labels["class_to_idx"]
    i2l = dict((index, name) for name, index in labels["class_to_idx"].items())
    n = len(l2i)

    return n, l2i, i2l


def create_image_dict(labels: dict):
    """
    Generate a list of labels and path to images (by split)
    """
    data_list = {}
    images_dir = os.path.join(DATASET_ROOT, "images")  # *** NEED TO CHANGE TO GCS MOUNTED DIR

    for split in sorted(os.listdir(images_dir)):
        split_dir = os.path.join(images_dir, split)
        if not os.path.isdir(split_dir):
            continue
        data_list[split] = []
        skipped = 0

        #   # Generate a list of labels and path to images
        #   base_path = os.path.join("combined", "images", split) # *** NEED TO CHANGE TO GCS MOUNTED DIR
        #   data_list[split] = []
        #   totals = 0

        for label in labels["class_to_idx"].keys():
            path = os.path.join(split_dir, label)
            if not os.path.exists(path):
                print(f"No {label} examples in the '{split}' directory - skipping.")
                continue
            for f in sorted(os.listdir(path)):
                if f.lower().endswith((".jpg", ".jpeg")):
                    data_list[split].append((label, os.path.join(path, f)))
                else:
                    skipped += 1

        print(f"{split.upper()} images: {len(data_list[split])} (skipped non-jpeg: {skipped})")

    missing = {"train", "val", "test"} - set(data_list)
    if missing or not data_list["train"]:
        raise RuntimeError(
            f"Expected non-empty train/val/test splits under {images_dir}; missing/empty: {missing or 'train'}"
        )

    return data_list


# Generate a random sample of index from training data
def _inspect_sample_data(data_list: dict, out_dir, data_split="train"):
    image_samples = np.random.randint(0, high=len(data_list[data_split]) - 1, size=12)

    fig = plt.figure(figsize=(20, 8))
    for i, img_idx in enumerate(image_samples):
        axs = fig.add_subplot(3, 4, i + 1)
        axs.set_title(data_list["train"][img_idx][0])
        # Read image
        image = cv2.imread(data_list["train"][img_idx][1])
        # convert to rgb
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        plt.imshow(image)
        plt.axis("off")

    plt.suptitle("Sample Images")
    plt.savefig(f"{out_dir}/sample_images.png")
    plt.close(fig)


def _get_splits(data_list):
    # Build data x, y
    train_x = [itm[1] for itm in data_list["train"]]
    train_y = [itm[0] for itm in data_list["train"]]

    val_x = [itm[1] for itm in data_list["val"]]
    val_y = [itm[0] for itm in data_list["val"]]

    test_x = [itm[1] for itm in data_list["test"]]
    test_y = [itm[0] for itm in data_list["test"]]

    return train_x, train_y, val_x, val_y, test_x, test_y


### IMAGE PREPROCESSING
# Load Image
def load_image(path, label):
    image = tf.io.read_file(path)
    image = tf.image.decode_jpeg(image, channels=NUM_CHANNELS)
    image = tf.image.resize_with_pad(image, IMAGE_SIZE, IMAGE_SIZE)  # add padding to prevent distortion
    return image, label


# Normalize pixels to [0, 1]; the model's first layer maps that to MobileNetV2's [-1, 1]
def normalize(image, label):
    image = image / 255
    return image, label


# preprocess labels
def _create_tf_data(x, y, num_classes: int, l2i: dict, batch_size, buffer_size=None):
    # Convert all y labels to numbers
    processed_y = [l2i[label] for label in y]
    # Converts to y to binary class matrix (One-hot-encoded)
    processed_y = to_categorical(processed_y, num_classes)
    # Create TF Dataset
    tf_data = tf.data.Dataset.from_tensor_slices((x, processed_y))
    # Apply all data processing logic
    if buffer_size:
        tf_data = tf_data.shuffle(buffer_size=buffer_size)
    tf_data = tf_data.map(load_image, num_parallel_calls=tf.data.AUTOTUNE)
    tf_data = tf_data.map(normalize, num_parallel_calls=tf.data.AUTOTUNE)
    tf_data = tf_data.batch(batch_size)
    tf_data = tf_data.prefetch(tf.data.AUTOTUNE)

    return tf_data


def load_data(args):
    """Read metadata + images from the mounted bucket and build the tf.data pipelines."""
    _, labels = _get_metadata()
    num_classes, label2index, _ = _create_lookups(labels)
    data_list = create_image_dict(labels)

    if args.eda:
        compute_dataset_metrics(data_list["train"] + data_list["val"] + data_list["test"])
        _inspect_sample_data(data_list, FIGS_DIR)

    train_x, train_y, val_x, val_y, test_x, test_y = _get_splits(data_list)

    data = dict(
        train=_create_tf_data(train_x, train_y, num_classes, label2index, args.batch_size, len(train_x)),
        val=_create_tf_data(val_x, val_y, num_classes, label2index, args.batch_size, len(val_x)),
        test=_create_tf_data(
            test_x, test_y, num_classes, label2index, args.batch_size
        ),  # NOT shuffled (report needs order)
        class_to_idx=labels["class_to_idx"],
        num_classes=num_classes,
    )
    data_details = dict(
        bucket=BUCKET,
        dataset_root=DATASET_ROOT,
        data_source="gcsfuse" if args.use_gcsfuse == "true" else "local",
        num_classes=num_classes,
        class_to_idx=labels["class_to_idx"],
        split_sizes={k: len(v) for k, v in data_list.items()},
        image_size=IMAGE_SIZE,
        preprocessing=PREPROCESSING,
        args=vars(args),
    )
    return data, data_details


### EXPERIMENT TRACKING
def get_api_key(filename):
    try:
        with open(filename) as file:
            # .strip() removes any accidental trailing whitespace or newlines
            return file.read().strip()
    except FileNotFoundError:
        print(f"Error: The file {filename} was not found.")
        return None


def setup_wandb():
    # Prefer the environment variable (docker run -e WANDB_API_KEY=...), fall back to a key file
    key = os.environ.get("WANDB_API_KEY") or get_api_key(WANDB_SECRETS)
    if not key:
        raise RuntimeError("No W&B key: set WANDB_API_KEY or provide a key file via WANDB_SECRETS.")
    wandb.login(key=key)


def start_run(name: str, config: dict, tags=()):
    if wandb.run is not None:
        wandb.finish()
    return wandb.init(project=PROJECT_ID, name=name, config=config, tags=list(tags), job_type="train")


def save_labels(class_to_idx):
    # label mapping is part of the model contract; stored next to the model files
    with open(os.path.join(experiment_name, "labels.json"), "w") as f:
        json.dump(class_to_idx, f, cls=JsonEncoder, indent=2)


def log_model_to_wandb(run, model, metrics, class_to_idx, config, aliases=None):
    """Bundle everything evaluate_save_model wrote for this model into one WandB artifact"""
    name = model.name

    # evaluate_save_model's "loss"/"accuracy" are TEST metrics
    other = {k: v for k, v in metrics.items() if k not in ("loss", "accuracy")}
    test_metrics = {"test_loss": metrics["loss"], "test_accuracy": metrics["accuracy"]}

    metadata = json.loads(
        json.dumps(
            {
                **config,
                **other,
                **test_metrics,
                "class_to_idx": class_to_idx,
                "input_shape": [IMAGE_SIZE, IMAGE_SIZE, NUM_CHANNELS],
                "tf_version": tf.__version__,
                "keras_version": keras.__version__,
            },
            cls=JsonEncoder,
        )
    )

    art = wandb.Artifact(name, type="model", metadata=metadata)
    for suffix in [
        ".keras",
        ".weights.h5",
        ".json",
        "_train_history.json",
        "_model_metrics.json",
        "_train_results.png",
    ]:
        art.add_file(os.path.join(experiment_name, name + suffix), name=name + suffix)
    art.add_file(os.path.join(experiment_name, "labels.json"), name="labels.json")
    run.log_artifact(art, aliases=aliases)

    run.summary.update(
        {
            "test_loss": metadata["test_loss"],
            "test_accuracy": metadata["test_accuracy"],
            "execution_time_min": metadata["execution_time"],
            "model_size_bytes": metadata["model_size"],
            "trainable_parameters": metadata["trainable_parameters"],
        }
    )


def log_classification_report(model, test_data, class_to_idx, run):
    """
    Needs an UNSHUFFLED, finite test_data that yields one-hot labels
    """
    class_names = [k for k, _ in sorted(class_to_idx.items(), key=lambda kv: kv[1])]
    idx = list(range(len(class_names)))

    y_true = np.concatenate([np.argmax(np.asarray(y), axis=1) for _, y in test_data])
    y_pred = np.argmax(model.predict(test_data), axis=1)

    print(classification_report(y_true, y_pred, labels=idx, target_names=class_names, zero_division=0))
    cm = confusion_matrix(y_true, y_pred, labels=idx)
    per_class = cm.diagonal() / np.maximum(cm.sum(axis=1), 1)
    for label, acc in zip(class_names, per_class):
        print(f"Accuracy for {label}: {acc:.4f}")

    run.log({"confusion_matrix": wandb.plot.confusion_matrix(y_true=y_true, preds=y_pred, class_names=class_names)})
    run.summary["per_class_accuracy"] = dict(zip(class_names, map(float, per_class)))


def train_and_log(model, config, data, epochs, aliases=None):
    """
    One phase end to end: W&B run -> fit -> local save -> W&B artifact -> report -> finish
    """
    config = {**config, "epochs": epochs}
    run = start_run(model.name, config, tags=[config["phase"]])
    try:
        t0 = time.time()
        res = model.fit(
            data["train"], validation_data=data["val"], epochs=epochs, callbacks=[WandbMetricsLogger()], verbose=2
        )
        execution_time = (time.time() - t0) / 60.0
        print("Training execution time (mins)", execution_time)

        history = res.history

        _, metrics = evaluate_save_model(
            model,
            data["test"],
            history,
            execution_time,
            config["learning_rate"],
            config["batch_size"],
            epochs,
            model.optimizer,
            save=True,
        )

        run.log({"training_curves": wandb.Image(os.path.join(experiment_name, model.name + "_train_results.png"))})

        log_model_to_wandb(run, model, metrics, data["class_to_idx"], config, aliases=aliases)
        log_classification_report(model, data["test"], data["class_to_idx"], run)
    finally:
        run.finish()  # always close, even if something above raised
    return history


### BUILD MODEL (mobilenet)
def build_mobilenet_model(image_height, image_width, num_channels, num_classes, model_name, train_base=False):

    # Load the base model with imagenet weights without top layer
    base_model = tf.keras.applications.MobileNetV2(
        include_top=False, weights="imagenet", input_shape=(image_height, image_width, num_channels)
    )
    base_model.trainable = train_base
    # base_model.summary(show_trainable=True, expand_nested=True)

    # Model input: pixels in [0, 1] (see PREPROCESSING)
    input = tf.keras.Input(shape=(image_height, image_width, num_channels), name="input")
    # MobileNetV2's ImageNet weights expect [-1, 1] (keras.applications.mobilenet_v2.preprocess_input
    # is x / 127.5 - 1). Done inside the model so the saved .keras file carries it and
    # cnn-deploy keeps feeding [0, 1].
    x = tf.keras.layers.Rescaling(scale=2.0, offset=-1.0, name="to_mobilenet_range")(input)
    # Add new layers on top of the model
    x = base_model(x, training=False)
    x = tf.keras.layers.GlobalAveragePooling2D()(x)
    # x = tf.keras.layers.Dropout(DROPOUT)(x) # optional for your own experiments
    x = tf.keras.layers.Dense(units=128, activation="relu")(x)
    predictions = tf.keras.layers.Dense(units=num_classes, activation="softmax", name="output")(x)
    model = tf.keras.models.Model(inputs=input, outputs=predictions, name=model_name)

    return model


def compile_model(model, learning_rate):
    model.compile(
        loss=LOSS_FUNC, optimizer=getattr(keras.optimizers, OPTIMIZER)(learning_rate=learning_rate), metrics=METRICS
    )


def prepare_for_finetuning(head_model, new_name, unfreeze_last):
    """
    - Re-wrap the trained head under a NEW name (so its saved files are not overwritten)
    - Unfreeze the top `unfreeze_last` layers of the MobileNet base (0 = whole base),
    - keep BatchNorm layers frozen. The caller must recompile afterwards.
    """
    model = keras.Model(inputs=head_model.inputs, outputs=head_model.outputs, name=new_name)
    base = next(layer for layer in model.layers if isinstance(layer, keras.Model))

    base.trainable = True
    if unfreeze_last > 0:
        for layer in base.layers[:-unfreeze_last]:
            layer.trainable = False
    for layer in base.layers:
        if isinstance(layer, keras.layers.BatchNormalization):
            layer.trainable = False
    return model


def head_model_name():
    return f"{BASE_ARCHITECTURE}_head_only"


def load_head_model(prev_experiment):
    """
    Load a head trained in an earlier run from the bucket mount: <DATA_DIR>/<prefix>/<experiment>/
    """
    blob_name = f"{MODEL_OUTPUT_PREFIX}/{prev_experiment}/{head_model_name()}.keras"
    local_path = os.path.join(tempfile.gettempdir(), head_model_name() + ".keras")
    print(f"Downloading gs://{BUCKET}/{blob_name}")
    storage.Client(project=PROJECT_ID).bucket(BUCKET).blob(blob_name).download_to_filename(local_path)
    return keras.models.load_model(local_path)


### PHASES
def base_config(args, data):
    return dict(
        loss_function=LOSS_FUNC,
        optimizer=OPTIMIZER,
        base_model=BASE_ARCHITECTURE,
        batch_size=args.batch_size,
        num_classes=data["num_classes"],
        image_size=IMAGE_SIZE,
        num_channels=NUM_CHANNELS,
        preprocessing=PREPROCESSING,
        gcs_output=gcs_destination(),
    )


def run_head_phase(args, data):
    config = dict(base_config(args, data), phase="head_only", learning_rate=args.head_lr, train_base=False)
    model = build_mobilenet_model(
        IMAGE_SIZE, IMAGE_SIZE, NUM_CHANNELS, data["num_classes"], head_model_name(), train_base=False
    )
    compile_model(model, args.head_lr)
    model.summary()
    train_and_log(model, config, data, epochs=args.head_epochs, aliases=["head_only"])
    return model


def run_finetune_phase(args, data, head_model):
    config = dict(
        base_config(args, data),
        phase="finetuning",
        learning_rate=args.ft_lr,
        train_base=True,
        unfreeze_last=args.unfreeze_last,
        parent_model=head_model.name,
    )
    model = prepare_for_finetuning(head_model, f"{BASE_ARCHITECTURE}_finetuning", args.unfreeze_last)
    compile_model(model, args.ft_lr)  # recompile is REQUIRED after changing trainable flags
    print(
        "Trainable params:",
        count_params(model.trainable_weights),
        "| frozen params:",
        count_params(model.non_trainable_weights),
    )
    train_and_log(model, config, data, epochs=args.ft_epochs, aliases=["finetuning"])
    return model


# -- MAIN -------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--phase", choices=["head_only", "finetuning", "both"], default="both")
    p.add_argument("--batch-size", type=int, default=32)
    p.add_argument("--head-epochs", type=int, default=15)
    p.add_argument("--head-lr", type=float, default=1e-3)
    p.add_argument("--ft-epochs", type=int, default=10)
    p.add_argument("--ft-lr", type=float, default=1e-5)
    p.add_argument(
        "--unfreeze-last", type=int, default=30, help="how many of the base model's top layers to unfreeze (0 = all)"
    )
    p.add_argument(
        "--prev-experiment",
        default=None,
        help="with --phase finetuning: experiment folder name under "
        f"gs://{BUCKET}/{MODEL_OUTPUT_PREFIX}/ containing the trained head",
    )
    p.add_argument("--eda", action="store_true", help="compute dataset metrics + sample image grid")
    # entrypoint.sh also reads this flag (to skip the mount), so keep its name and values in sync there
    p.add_argument(
        "--use-gcsfuse",
        type=str.lower,
        choices=["true", "false"],
        default="true",
        help="true: read the dataset from the gcsfuse mount of the bucket; "
        "false: read the local copy at LOCAL_DATA_DIR (no bucket reads for images)",
    )
    return p.parse_args()


def main():
    args = parse_args()
    if args.phase == "finetuning" and not args.prev_experiment:
        raise SystemExit("--phase finetuning needs --prev-experiment <experiment folder name>")

    setup_wandb()
    select_data_source(args)
    data, data_details = load_data(args)

    create_experiment()  # ---------------------> one local folder for both phases
    save_labels(data["class_to_idx"])
    keras.backend.clear_session()

    head_model = None
    if args.phase in ("head_only", "both"):
        head_model = run_head_phase(args, data)
        upload_experiment(data_details)  # push after each phase so a later crash can't lose it

    if args.phase in ("finetuning", "both"):
        if head_model is None:
            head_model = load_head_model(args.prev_experiment)
        run_finetune_phase(args, data, head_model)
        upload_experiment(data_details)


if __name__ == "__main__":
    main()
