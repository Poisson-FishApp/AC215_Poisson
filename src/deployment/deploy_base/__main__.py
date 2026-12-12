import os

import pulumi
import pulumi_gcp as gcp

# The pieces that outlive the cluster. They live in their own stack, so the cluster can be destroyed
# and recreated without the app's address changing (the QR code keeps working).
project = pulumi.Config("gcp").require("project")
region = os.environ["GCP_REGION"]
app_name = "poisson"
labels = {"app": app_name}

# The Gateway's IP. Global, because the gke-l7-global-external-managed load balancer is; the Gateway
# asks for it by name (spec.addresses: NamedAddress).
gateway_ip = gcp.compute.GlobalAddress(
    f"{app_name}-gateway-ip",
    name=f"{app_name}-gateway-ip",
    description="Poisson GKE Gateway",
    labels=labels,
)

# The image registry already exists: deploy.sh setup made it for Cloud Run, and both deployments
# share it. (The course's example creates its registry here.)
registry = f"{region}-docker.pkg.dev/{project}/{app_name}"

# The Google service account each workload acts as, through Workload Identity. Made by deploy.sh setup
# with only the roles each needs (Gemini, read access to its bucket); the Cloud Run services use them too.
service_accounts = {
    name: f"{name}@{project}.iam.gserviceaccount.com"
    for name in ["api-service", "rag-service", "location-service", "detector-service", "zero-shot-deploy"]
}

# Export values
pulumi.export("gateway_ip", gateway_ip.address)
pulumi.export("gateway_ip_name", gateway_ip.name)
pulumi.export("registry", registry)
pulumi.export("service_accounts", service_accounts)
