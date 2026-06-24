# Infrastructure

Holds non-Python infra assets for the RAG pipeline:

- `docker/`   — production Dockerfiles for the API and worker images (task 1.4).
- `alerts/`   — Prometheus alert rules (task 10.7).
- `helm/`     — Kubernetes Helm chart for deployment (task 12.6).
- `terraform/` — IaC for managed infra (task 12.5).

Subdirectories are added as the corresponding tasks land. This folder is not a Python package.
