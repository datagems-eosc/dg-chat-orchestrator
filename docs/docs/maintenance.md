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

The DataGEMS release process (dg-feature-tracking#7):

1. Issues worked on for the next release go to the open milestone `vNext`.
2. Decide the version from what changed: a breaking API or configuration change is a
   MAJOR, new features a MINOR, fixes only a PATCH. Rename the milestone `vNext` to it,
   e.g. `v1.1.0`, and open a new `vNext`.
3. Bump `version` in `pyproject.toml`, `chat_orchestrator/__init__.py` and the project's
   entry in `uv.lock`, and write the version's section in `CHANGELOG.md` (breaking
   changes first, then added, changed, fixed; dependencies on other components).
4. Merge to `main`, tag `vX.Y.Z` on `main` and push the tag. **Build and Push Chat
   Orchestrator Image** runs the tests, publishes `ghcr.io/datagems-eosc/dg-chat-orchestrator:vX.Y.Z`
   (with the tag and commit reported by `/monitoring/health-check`), then the GitHub
   Release: the `CHANGELOG.md` section, the commits since the previous tag and the
   milestone's issues. `scripts/release_notes.sh HEAD` previews it.
5. Set the image tag in `dg-chat-orchestrator-deployment-dev`, deploy, and check
   `/monitoring/health-check` reports the new version. Prod is updated only as part of a
   platform release, through `dg-chat-orchestrator-deployment-prod`.
6. Run **Deploy Docs (On-Demand)** with the release tag, e.g. `v1.1.0`, as the other
   components label their docs.
7. Close the milestone once the release is verified in dev.

Tags are never moved or deleted; a wrong release is fixed by a new PATCH release.

## On-Demand Workflows

CodeQL scan, Trivy vulnerability scan (with an image tag) and radon code metrics can be
run from the repository's Actions tab.
