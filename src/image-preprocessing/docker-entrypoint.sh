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

# Execute the command passed as arguments to the script
exec "$@"
