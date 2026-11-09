#!/bin/bash

echo "Container is running!!!"
echo "Architecture: $(uname -m)"

echo "Environment ready! Virtual environment activated."
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

# The mounted repo is owned by the host user; let git (used by DVC) read it
git config --global --add safe.directory /poisson

# Activate virtual environment
echo "Activating virtual environment..."
source /.venv/bin/activate

# Whether BioCLIP will run on a GPU (only with docker-compose.gcp.yml on a VM with one)
python -c "import torch; print('CUDA GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none, running on CPU')"

# Execute the command passed as arguments to the script
exec "$@"
