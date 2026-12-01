# Maintenance

## Development

```bash
make install     # uv environment and pre-commit hooks
make check       # lock file and linters
make test        # unit tests, no network
make test-live   # SCAYLE and DMM smoke tests (VPN, .env)
make run         # local server on :8000
```

## When SCAYLE Renames the Model

`/monitoring/health-check` reports `model_available: false`. Pick the new id from the
SCAYLE model list, set `AGENT_MODEL` in the deployment's ConfigMap and redeploy with
`--restart`. Run `make test-live` with the new id first: the agent needs a model that
calls tools.

## When the API Changes

Run `make docs-openapi` and commit `docs/docs/content/openapi.json`;
`tests/test_openapi_doc.py` fails until you do.

## Release

1. Bump `version` in `pyproject.toml` and `chat_orchestrator/__init__.py`.
2. Tag `vX.Y.Z` and push the tag; the image is published to GHCR.
3. Update the image tag in the dev deployment repository, deploy, check; then prod.
4. Run **Deploy Docs (On-Demand)** with the version.

## On-Demand Workflows

CodeQL scan, Trivy vulnerability scan (with an image tag) and radon code metrics can be
run from the repository's Actions tab.
