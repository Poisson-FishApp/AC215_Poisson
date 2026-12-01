# System tests

The app's user flows over real HTTP, against the running containers: the frontend (production build),
api-service and location-service are real; the model services are one stand-in server
(`stub_services.py`) with fixed answers in the real shapes. No GCP access needed.

From the repo root:

```bash
docker compose -f docker-compose.ci.yml up -d --build --wait     # app at http://localhost:8080, API at :9000
mkdir -p test-results
docker compose -f docker-compose.ci.yml run --rm system-tests    # these tests
docker compose -f docker-compose.ci.yml down
```

Without the app running, `pytest` skips them, so the service's `pytest` runs only its unit and integration
tests. More in [docs/testing.md](../../../../docs/testing.md).
