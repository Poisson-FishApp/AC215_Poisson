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

# HTTPS: Google-managed certificates in Certificate Manager, which Google renews on its own, all in one
# certificate map: the Gateway finds them through it (the networking.gke.io/certmap annotation).
#   app:domain     the app's name, poisson.lol, and www.poisson.lol: checked through DNS (the CNAME records
#                  in the dns_records output, added at Porkbun), so it needs nothing from the Gateway
#   app:lb_domain  poissonfishing.duckdns.org: DuckDNS can't hold those CNAME records, so Google checks it
#                  through the load balancer instead, once the Gateway serves it on port 443
# Each is issued within an hour or so of its DNS being right (scripts/certificate.sh).
config = pulumi.Config("app")
domain = config.get("domain")
lb_domain = config.get("lb_domain")
certificate_map = None
dns_records = []
if domain or lb_domain:
    certificate_map = gcp.certificatemanager.CertificateMap(
        f"{app_name}-certmap",
        name=f"{app_name}-certmap",
        description="Poisson's certificates, for the GKE Gateway",
        labels=labels,
    )


def map_entry(resource_name, hostname, certificate):
    gcp.certificatemanager.CertificateMapEntry(
        resource_name,
        name=resource_name,
        map=certificate_map.name,
        hostname=hostname,
        certificates=[certificate.id],
        labels=labels,
    )


if lb_domain:
    lb_certificate = gcp.certificatemanager.Certificate(
        f"{app_name}-certificate",
        name=f"{app_name}-certificate",
        description=f"Poisson: {lb_domain}",
        scope="DEFAULT",  # global: for the global external load balancer
        managed=gcp.certificatemanager.CertificateManagedArgs(domains=[lb_domain]),
        labels=labels,
    )
    map_entry(f"{app_name}-certmap-entry", lb_domain, lb_certificate)

if domain:
    names = [domain, f"www.{domain}"]
    authorizations = [
        gcp.certificatemanager.DnsAuthorization(
            f"{app_name}-dns-auth-{i}",
            name=f"{app_name}-dns-auth-{i}",
            description=f"Poisson: proof of {name}",
            domain=name,
            labels=labels,
        )
        for i, name in enumerate(names)
    ]
    domain_certificate = gcp.certificatemanager.Certificate(
        f"{app_name}-domain-certificate",
        name=f"{app_name}-domain-certificate",
        description=f"Poisson: {', '.join(names)}",
        scope="DEFAULT",
        managed=gcp.certificatemanager.CertificateManagedArgs(
            domains=names, dns_authorizations=[a.id for a in authorizations]
        ),
        labels=labels,
    )
    for i, name in enumerate(names):
        map_entry(f"{app_name}-certmap-entry-domain-{i}", name, domain_certificate)
    # The records to add at the domain's DNS host (Porkbun): Google's proof records, and the names' A records
    dns_records = [{"type": "A", "name": name, "data": gateway_ip.address} for name in names] + [
        {
            "type": a.dns_resource_records[0].type,
            "name": a.dns_resource_records[0].name,
            "data": a.dns_resource_records[0].data,
        }
        for a in authorizations
    ]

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
pulumi.export("domain", domain or lb_domain or "")  # the app's address: the others redirect to it
pulumi.export(
    "aliases", ([f"www.{domain}"] if domain else []) + ([lb_domain] if domain and lb_domain else [])
)
pulumi.export("dns_records", dns_records)
pulumi.export("certificate_map", certificate_map.name if certificate_map else "")
