import fnmatch
import hashlib
import os
from pathlib import Path

import pulumi
import pulumi_docker_build as docker_build
from pulumi import CustomTimeouts

# The registry comes from the long-lived base stack
base = pulumi.StackReference(f"organization/poisson-base/{pulumi.get_stack()}")
registry_url = base.require_output("registry")

# Each image: its folder (mounted at /<folder> in the deployment container), its Dockerfile, and the
# stage to build. The Python services' Dockerfiles also have a `test` stage for CI; GKE runs `production`.
IMAGES = {
    "frontend": ("frontend", "Dockerfile", None),
    "api-service": ("api-service", "Dockerfile", "production"),
    "rag-service": ("llm-rag", "Dockerfile.rag-service", "production"),
    "location-service": ("location-service", "Dockerfile", "production"),
    "detector-service": ("detector-service", "Dockerfile", "production"),
    "zero-shot-deploy": ("zero-shot-deploy", "Dockerfile.cpu", "production"),  # CPU only: no GPU nodes
}
# Never part of an image
SKIP = {
    ".git",
    ".venv",
    "node_modules",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".DS_Store",
    "coverage",
    "test-results",
    "htmlcov",
}


def ignored_patterns(context: Path) -> list[str]:
    """The folder's .dockerignore patterns (data folders such as llm-rag's docs/), so the tag ignores
    what the build ignores."""
    ignore = context / ".dockerignore"
    if not ignore.exists():
        return []
    return [
        line.strip().strip("/")
        for line in ignore.read_text().splitlines()
        if line.strip() and not line.startswith("#") and not line.startswith("!")
    ]


def content_tag(context: Path) -> str:
    """A tag from the service's files: unchanged code keeps its tag (and running pods), any change gets a
    new one. A timestamp would roll every pod on every `pulumi up`, a git commit would miss local edits."""
    patterns = ignored_patterns(context)

    def ignored(relative: str) -> bool:
        return any(fnmatch.fnmatch(relative, p) or relative.startswith(p + "/") for p in patterns)

    files = []
    for root, dirs, names in os.walk(context):
        here = Path(root).relative_to(context)
        # Prune skipped folders (node_modules, llm-rag's docs/, ...) instead of walking them
        dirs[:] = [d for d in dirs if d not in SKIP and not ignored((here / d).as_posix())]
        files += [here / n for n in names if n not in SKIP and not ignored((here / n).as_posix())]
    digest = hashlib.sha256()
    for relative in sorted(files, key=lambda f: f.as_posix()):
        digest.update(relative.as_posix().encode() + b"\0" + (context / relative).read_bytes() + b"\0")
    return digest.hexdigest()[:12]


for name, (folder, dockerfile, target) in IMAGES.items():
    # ../../<folder> is the folder's mount in the deployment container (/frontend, /api-service, ...)
    context_path = Path("../..") / folder
    image = docker_build.Image(
        f"build-{name}",
        tags=[pulumi.Output.concat(registry_url, "/", name, ":k8s-", content_tag(context_path))],
        context=docker_build.BuildContextArgs(location=str(context_path)),
        dockerfile=docker_build.DockerfileArgs(location=str(context_path / dockerfile)),
        target=target,
        platforms=[docker_build.Platform.LINUX_AMD64],  # GKE nodes run amd64
        push=True,
        opts=pulumi.ResourceOptions(custom_timeouts=CustomTimeouts(create="45m"), retain_on_delete=True),
    )
    # The digest-pinned reference is what the workloads deploy
    pulumi.export(f"{name.replace('-', '_')}_ref", image.ref)
