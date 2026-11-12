# Image for the Vertex AI pipeline components (vertex_pipeline.py): FishNet prep,
# iNaturalist pseudo-labeling, training and evaluation all run in this one image.
# ultralytics' official image ships PyTorch with CUDA, so the same image runs the
# CPU smoke pipeline and real GPU training. Built by Cloud Build (see README).
FROM ultralytics/ultralytics:8.3.253

WORKDIR /app
ENV PYTHONUNBUFFERED=1

# kfp is baked in so Vertex doesn't pip-install it at container start
RUN pip install --no-cache-dir \
    "google-cloud-storage>=3.17,<4" \
    "google-cloud-secret-manager>=2.20,<3" \
    "remotezip>=0.12.3,<1" \
    "pandas>=2.2,<3" \
    "wandb>=0.31,<1" \
    "kfp>=2.9,<3"

COPY prepare_data.py pseudo_label.py train.py pipeline_utils.py ./
