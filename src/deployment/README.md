# Deployment: Kubernetes on GKE

Poisson runs on a GKE cluster in `us-central1-a`, built and deployed the way the course's example app
does it ([dlops-io/cheese-app-v3](https://github.com/dlops-io/cheese-app-v3) and
[cheese-app-v4](https://github.com/dlops-io/cheese-app-v4)): Pulumi creates the cloud resources, plain
Kubernetes YAML (with kustomize) describes the workloads, and a GitHub Actions workflow deploys every
change merged into `main`.

```
              https://poisson.lol        http://136.81.243.75 (static IP, deploy_base)
                                │
                 GKE Gateway: Google's global external load balancer (k8s/gke/gateway.yaml)
                   /api/* ──────┤────────── /*
                                │
       ┌────────────────────────┼─────────────────────────────── namespace poisson ──┐
       │   api-service (2-6 pods, HPA)                     frontend (2 pods)          │
       │      │ http://<service>:<port>, no ID tokens                                 │
       │      ├── rag-service ── Gemini (Vertex AI), index from gs://rag-regulation-docs
       │      ├── zero-shot-deploy ── BioCLIP 2 on CPU, release from gs://poisson-app │
       │      ├── location-service ── boundaries from gs://poisson-app                │
       │      └── detector-service ── ONNX detector from gs://poisson-app             │
       │   Each pod acts as its own Google service account (Workload Identity)       │
       └───────────────────────────────────────────── 2 × e2-standard-4, private ───┘
```

- **One address.** The Gateway sends `/api/*` to the API, without the `/api` (the API serves `/chat`,
  `/predict`, ...), and everything else to the web app. The page and the API share the address, so
  there's no CORS to configure, and the frontend's `config.js` simply says `/api`.
- **No key files in the cluster.** Each workload runs as a Kubernetes ServiceAccount bound to the Google
  service account of the same name, the ones `deploy.sh setup` made for Cloud Run with only the roles each
  needs. Inside the cluster the API calls the other services on plain `http://`, so it sends no ID
  tokens (`api/service_auth.py`).
- **No cold starts.** Unlike Cloud Run, which scales to zero, at least one copy of every service is always
  running. The fish identifier takes a few minutes to start (it downloads 1.7 GB of weights). Its update
  stops the old copy before starting the new one, because the two nodes have no room for both (it
  requests 2.5 CPUs): fish identification is unavailable for those minutes, only when that service or
  its model version changes. The other services roll a pod at a time, without a gap.
- **Pinned data.** `rag-service` serves a pinned regulation index (`RAG_INDEX` in
  `scripts/deploy-k8s.sh`, the same as `deploy.sh`'s), and `location-service` and `zero-shot-deploy`
  share one zero-shot release, the newest complete one at deploy time.

## What's here

| Path | What it is |
|---|---|
| `Dockerfile`, `docker-shell.sh`, `docker-entrypoint.sh` | The deployment container: gcloud, kubectl, Pulumi and the Docker CLI at pinned versions. Docker is all a laptop needs |
| `deploy_base/` | Pulumi: the Gateway's static IP, which outlives the cluster (the QR code keeps working) |
| `deploy_images/` | Pulumi: builds the six images and pushes them to Artifact Registry (`us-central1-docker.pkg.dev/ac215-poisson/poisson`). Each tag is a hash of the service's files, so unchanged services keep their image and their pods |
| `deploy_k8s/` | Pulumi: a VPC with Cloud NAT, a zonal GKE cluster with private nodes, Workload Identity and the Gateway API, a node pool (2 × `e2-standard-4`), and the Workload Identity bindings |
| `k8s/base/` | The workloads: a Deployment and a Service for each service, their ServiceAccounts, the shared ConfigMap and the API's HorizontalPodAutoscaler |
| `k8s/gke/` | The Gateway and HTTPRoute, the load balancer's health checks and its 200 s timeout |
| `scripts/deploy-k8s.sh` | Writes this project's settings (images, project, release, index, service accounts, IP) into an overlay in `.local/` and applies it, then waits for every rollout |
| `scripts/deploy-app.sh` | `deploy_images`, then `deploy-k8s.sh`: what the Deploy app workflow runs |
| `scripts/destroy-k8s.sh` | Takes the cluster down cleanly (the Gateway's load balancer first) |
| `scripts/load.sh` | Keeps the API busy, to watch the autoscaler |
| `scripts/certificate.sh` | The HTTPS certificates' state; `wait` checks until Google has issued them |
| `k8s/https-redirect/` | The redirects to `https://poisson.lol`, added by `deploy-k8s.sh` when there's a domain |
| `scripts/scale-demo.sh` | The scaling demo, each command printed before its output: the web app scaled by hand, then the API's autoscaler under load |
| `scripts/check.sh` | shellcheck, Ruff, the gate's and pipeline helpers' tests, and a render of the YAML; CI runs it |
| `scripts/models.sh`, `model_gate.py`, `model_thresholds.json` | Model versions in the Vertex AI Model Registry, and the deployment gate ([Model versions](#model-versions)) |
| `scripts/retrain.sh` | Builds a model pipeline's image if new and submits the pipeline to Vertex AI (the Retrain workflow runs it; `src/` is mounted read-only at `/src` for it) |
| `scripts/promote-and-deploy.sh` | Registers a published version, gates and promotes it, and deploys it (the Promote model workflow runs it) |
| `retrain_policy.py` | The detector's weekly new-data check |

Why not the course's sizes: the fish identifier (BioCLIP 2 on CPU, no GPU quota) needs about 3 vCPUs and
5–7 GB, more than an `e2-standard-2` node has, so the nodes are `e2-standard-4`.

## Prerequisites

- Docker, and the repo next to a `secrets/` folder as in the main README.
- The **deployment** service account's key at `secrets/deployment.json`. The account has the course's
  roles (Compute Admin, Artifact Registry Administrator, Kubernetes Engine Admin, Storage Admin, Service
  Account User, Service Account Admin) plus Logs Writer, Monitoring Metric Writer and Monitoring Viewer:
  the nodes run as it, and those let the app's logs reach Cloud Logging. Ask a project owner for a key
  (`gcloud iam service-accounts keys create`); never commit it.
- The Cloud Run setup already done once (`./deploy.sh setup` from the repo root): the image repository
  and the services' Google service accounts.
- For the model registry, the deployment account also needs **Vertex AI User**, granted once by a project
  owner:
  ```bash
  gcloud projects add-iam-policy-binding ac215-poisson \
    --member serviceAccount:deployment@ac215-poisson.iam.gserviceaccount.com \
    --role roles/aiplatform.user --condition None
  ```
  or, in the Console, IAM & Admin → IAM → the `deployment` account → edit → add the Vertex AI User role.
- The models registered and promoted (below, [Model versions](#model-versions)): `deploy-k8s.sh` stops if
  either model has no `production` version.

## Deploy

All commands run in the deployment container. From `src/deployment`:

```bash
./docker-shell.sh
```

It logs in to Google Cloud with the key and keeps Pulumi's state in `gs://ac215-poisson-pulumi-state-bucket`.

1. The static IP, once:
   ```bash
   cd deploy_base && pulumi stack select dev --create && pulumi up --stack dev && cd ..
   ```
2. Build and push the images (the first time takes a while: the fish identifier's image is 1.6 GB):
   ```bash
   cd deploy_images && pulumi stack select dev --create && pulumi up --stack dev && cd ..
   ```
3. The network and the cluster, about 10 minutes:
   ```bash
   cd deploy_k8s && pulumi stack select dev --create && pulumi up --stack dev && cd ..
   ```
4. The workloads and the Gateway, up to 15 minutes the first time (the fish identifier's download):
   ```bash
   ./scripts/deploy-k8s.sh
   ```
   It ends with the app's address. The load balancer can take a few minutes more before it answers.

Later changes: `./scripts/deploy-app.sh`, or merge into `main` and let GitHub Actions do it.

Look around:
```bash
kubectl -n poisson get pods,svc,hpa
kubectl -n poisson get gateway,httproute
kubectl -n poisson logs deploy/api-service --tail 20
```

## Model versions

The models are versioned in the **Vertex AI Model Registry** (Vertex AI → Model Registry, us-central1).
The files stay where training publishes them, one folder per version, never overwritten; the registry
records each version and which one is in production:

| Registered model | Version folder | Served by |
|---|---|---|
| `fish-detector` | `gs://poisson-app/models/fish-detector/run_<ts>/` (`best.onnx`, `metrics.json`) | `detector-service` |
| `zero-shot` | `gs://poisson-app/models/zero-shot/release_<ts>/` (`release.json` names its BioCLIP 2 weights) | `zero-shot-deploy`, `location-service` |

Each version also records its serving image in Artifact Registry (pinned by digest, from `deploy_images`)
and a description made from the scores published with it (`metrics.json`, `release.json`).
`deploy-k8s.sh` deploys the version with the `production` alias, and labels the pods with it
(`poisson/model-version`), so a new version rolls only the pods that serve it.

In the deployment container:

```bash
./scripts/models.sh list                                   # every version, its aliases and folder
./scripts/models.sh register fish-detector gs://poisson-app/models/fish-detector/run_<ts>/
./scripts/models.sh promote fish-detector 2                # "production" -> version 2
./scripts/deploy-k8s.sh                                    # serve it
```

`register` makes a new version once per folder (again on the same folder, it finds the existing one);
`--promote` also moves `production` to it. Promoting changes nothing until the next deploy: run
`./scripts/deploy-k8s.sh`, or **Run workflow** on Deploy app.

**The deployment gate.** `promote` moves `production` only if the version's published scores meet the
thresholds in `model_thresholds.json` and aren't worse than the production version's by more than each
metric allows (`model_gate.py`); otherwise it prints each check and stops. `register` records every
candidate and notes the gate's verdict in the version's description. Rolling back to an older version
usually means accepting lower scores, so it takes `promote <model> <version> --force`. The metrics,
thresholds and why they were chosen: [docs/model-validation.md](../../docs/model-validation.md).

**Automatically.** When a model's Vertex AI pipeline publishes a version, the **Promote model** workflow runs
`scripts/promote-and-deploy.sh`: register, gate, promote and deploy, or fail with production unchanged. The
**Retrain** workflow starts the pipelines ([docs/ml-pipeline.md](../../docs/ml-pipeline.md)).

The first time, register what is in production today:

```bash
./scripts/models.sh register fish-detector gs://poisson-app/models/fish-detector/run_1794104166/ --promote
gcloud storage ls gs://poisson-app/models/zero-shot/          # the newest complete release_<ts>/
./scripts/models.sh register zero-shot gs://poisson-app/models/zero-shot/release_<ts>/ --promote
```

To try a model without touching the registry, override it for one deploy: `ZERO_SHOT_RELEASE=release_<ts>`
or `DETECTOR_MODEL=models/fish-detector/run_<ts>/best.onnx` before `./scripts/deploy-k8s.sh`.

Turning on object versioning for the bucket (`gcloud storage buckets update gs://poisson-app
--versioning`) keeps a registered version's files recoverable even if someone overwrites them by mistake.

## Scaling

`./scripts/scale-demo.sh` runs both parts below and prints every command before its output, ready for
screenshots; `manual` or `auto` runs one.

A run on 2026-12-12 is in `demo/`: by hand, the web app went from 2 to 4 ready copies in 11 s and back
(`demo/scale-demo-manual.log`); under 20,000 requests, 48 at a time, the API's CPU reached about 240% of
its target and the autoscaler went from 2 to 6 copies, every request answered (95% within 2 s), then back
to 2 a minute after the load stopped (`demo/scale-demo-auto.log`).

**By hand** (the MS5 demo). The frontend and the model services have a fixed number of copies; change one
and watch the new pods start and become ready:

```bash
kubectl -n poisson get deploy
kubectl -n poisson scale deployment/frontend --replicas=4
kubectl -n poisson get pods -l app=frontend -w        # Ctrl+C once all 4 are Running and 1/1
kubectl -n poisson scale deployment/frontend --replicas=2
kubectl -n poisson get pods -l app=frontend -w        # two of them terminate
```

The same works for `location-service` and `detector-service`. The API's copies belong to its autoscaler,
so `kubectl scale` on it is undone within a minute: change its range instead, e.g.
`kubectl -n poisson patch hpa api-service -p '{"spec":{"minReplicas":4}}'`, then back to 2.

**Automatically.** The API's HorizontalPodAutoscaler (`k8s/base/hpa.yaml`) keeps 2 to 6 copies, adding one
when their average CPU passes 70% of the 250m each requests. In one shell:
```bash
kubectl -n poisson get hpa,pods -l app=api-service -w
```
and in another (`./docker-shell.sh` again joins the same container):
```bash
./scripts/load.sh 5000 32 https://poisson.lol
```
The requests ask for Florida's species list, which the API fetches and compresses: they cost CPU in the
API but never call Gemini or the fish identifier. The extra pods leave about a minute after the load stops.

## Continuous deployment

`.github/workflows/deploy-app.yml`: when a push to `main` (a merged pull request) changes one of the
services or `src/deployment`, it runs CI (`ci.yml`) and, once that passes, `./docker-shell.sh
./scripts/deploy-app.sh`, which rebuilds only the images whose files changed and rolls them out a pod at a
time. `/deploy-app` in a commit message on `main`, or **Run workflow** under Actions, deploys whatever
changed, as in the course's example. It needs, under the repository's **Settings > Secrets and variables >
Actions**:
- secret `GOOGLE_APPLICATION_CREDENTIALS`: the contents of `deployment.json`
- variable `GCP_PROJECT`: `ac215-poisson`

## HTTPS

The app's address is **https://poisson.lol** (bought at Porkbun). `www.poisson.lol` and
`poissonfishing.duckdns.org` (a free DuckDNS name, set up first) lead there too, and every `http://` address
redirects to it; the bare IP keeps answering over HTTP, as a fallback (a certificate can't cover an IP).
HTTPS, which the course's example doesn't have, comes from:
- `deploy_base` (`app:domain` and `app:lb_domain` in `Pulumi.dev.yaml`): Google-managed certificates in
  Certificate Manager, which Google renews on its own, and the certificate map holding them.
  - `poisson.lol` and `www.poisson.lol` are checked through DNS: Google's proof is a CNAME record per name,
    which the stack prints with the names' A records (`pulumi stack output dns_records`); they're added in
    Porkbun's DNS settings, after deleting Porkbun's default parking records.
  - `poissonfishing.duckdns.org` can't hold those CNAME records, so Google checks it through the load
    balancer once the Gateway serves it on port 443. DuckDNS's nameservers sometimes answer the CAA lookup
    every certificate authority must make with a malformed reply, so attempts can fail with `CAA` before
    one succeeds (on 2026-12-12 the third did, about 15 minutes in); renewals retry the same way.
- `k8s/gke/gateway.yaml`: a second listener, HTTPS on port 443, using the certificate map
  (`networking.gke.io/certmap`); the app's route serves both listeners.
- `k8s/https-redirect/`: `http://` on every name, and `https://` on the other names, redirect (301) to
  `https://poisson.lol`. `HTTPS_REDIRECT=0 ./scripts/deploy-k8s.sh` leaves them out, e.g. for a new name
  whose certificate isn't issued yet (the redirect would lead to a page that fails).

`./scripts/certificate.sh` shows each certificate's state (`PROVISIONING`, then `ACTIVE`), and
`./scripts/certificate.sh wait` checks every minute until all are ready. `DRY_RUN=1 ./scripts/deploy-k8s.sh`
prints the YAML it would apply. The deployment account needs Certificate Manager Editor for this. Without a
domain, `deploy-k8s.sh` leaves out the HTTPS listener and the redirects, and the app is HTTP only, as in the
course's example.

## Take it down

```bash
./scripts/destroy-k8s.sh
```
Deletes the workloads first (so GKE removes the load balancer), then the cluster and network. The static IP
stays (`deploy_base`), so the app keeps its address when the cluster comes back. While it runs, the
cluster costs roughly $8 a day (2 nodes, Cloud NAT, the load balancer).

## Known limits

- **HTTPS needs a name.** The certificates cover the names, not the bare IP, so `http://136.81.243.75`
  stays HTTP (a fallback if DNS has trouble), and "Use my location" only appears on the HTTPS addresses.
- The regulation-refresh job stays a Cloud Run Job (`./deploy.sh rag-refresh`), and Cloud Run keeps
  serving the app too, as a fallback.
- `/chat`'s rate limit is kept per API pod, so with N pods a client can ask N × 10 questions a minute.

## Sign-in

On for anyone with a Google account: `GOOGLE_CLIENT_ID` in `k8s/base/config.yaml` (the "Poisson web" OAuth client)
goes into the `poisson-config` ConfigMap on every deploy, by hand or by the Deploy app workflow; api-service checks
tokens for it and the frontend puts it in `config.js`. Signing in is optional (`SIGN_IN_REQUIRED: "false"`): the app
works without it, and signing in keeps the catch log in your account; `"true"` puts a sign-in screen before
everything. To limit who may sign in, set `ALLOWED_DOMAINS` or `ALLOWED_EMAILS` there (or as environment
variables for one deploy). To turn sign-in off, empty `GOOGLE_CLIENT_ID`. See [src/api-service](../api-service/README.md#sign-in) for the OAuth client and who may sign in.
