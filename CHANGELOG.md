# Changelog

Release notes per version. The GitHub Release of each tag shows its section, followed by
the commits since the previous tag and the issues of the milestone named like the tag.

## v1.0.0

The first release, under the DataGEMS release process (datagems-eosc/dg-feature-tracking#7):
SemVer from `v1.0.0`, one milestone per release, notes per version, and deployment only
through `dg-chat-orchestrator-deployment-dev` and `-prod`.

### Added

- **`POST /api/v1/answer`.** Answers a user's question from the datasets selected for
  it. The request is `{question, datasetIds, conversationId?}` (camelCase). The response
  is an `execution` section (`status`, `outputs`, `errors`) with one `markdown` output,
  the answer. This is the shape proposed in datagems-eosc/dg-app-ui#421.
- **Answer agent on SCAYLE.** An LLM writes a plan from the dataset profiles, then
  answers step by step with two tools:
  - `tabular_qa`: one read-only DuckDB SQL query over a dataset's tables. The tables
    come from its files (CSV, TSV, Parquet, JSON, from the dataset storage) or from its
    PostgreSQL database, attached read-only.
  - `text_qa`: searches cross-dataset discovery for its question in one dataset, and
    answers from the passages found.
- **Profiles from DMM.** Each dataset's Croissant profile is read from DMM with the
  caller's token.
- **Dataset context grants (datagems-eosc/dg-feature-tracking#8, A4).** A dataset is
  used only when the caller holds `dg_ds-search` or `dg_ds-power-search` on it. The
  grants are read from the Gateway (`GET /api/principal/me/context-grants/dataset`)
  with the caller's token. Datasets without a grant are listed in `execution.errors`
  (`DATASET_NOT_ALLOWED`). When none is left, the request gets `403 NO_DATASET_ALLOWED`.
  Callers with `dg_admin` or `dg_system` are not checked.
- **Common DataGEMS error format (datagems-eosc/dg-feature-tracking#9).** Every `4XX`
  and `5XX` response has `source` (`dg-chat-orchestrator`), `code`, `visibility`,
  `message`, optional `context`, `correlationId` and `causes`. The codes are listed on
  the documentation's *Status & Error Codes* page.
- **Release in the health checks.** `/` and `/monitoring/health-check` report
  `version`, the image's release tag (e.g. `v1.0.0`); the health check also reports
  `commit`, and whether SCAYLE (with the configured model), DMM and cross-dataset
  discovery answer.
- **Release workflow.** A tag runs the tests before the image is built, then publishes
  the GitHub Release from this file, the commits and the milestone.

### Security

- **Authentication is on by default.** `ENABLE_AUTH` defaults to `true`;
  `ENABLE_AUTH=false` is for local runs only and logs a warning at startup.
- **`dg_user` is required for user callers.** The legacy realm role `user` is not
  accepted. Accepted roles: `dg_user`, `dg_admin`, `dg_system`, `dg_dataset-curator`.
- The public health check no longer includes the text of upstream errors, which could
  name internal hosts; the cause is logged.

### Configuration

- **No environment hosts in code (datagems-eosc/dg-feature-tracking#6).** `DMM_BASE_URL`,
  `CDD_BASE_URL`, `OIDC_ISSUER` and the new `GATEWAY_API_URL` have no default. The
  service does not start without the first two, nor, with authentication on, without the
  last two. The dev and prod deployments set them all.
- New: `GATEWAY_API_URL`, `GATEWAY_VERIFY_SSL`, `GATEWAY_TIMEOUT`.

### Dependencies

- DataGEMS AAI: the client and audience `dg-chat-orchestrator` in the `datagems` client
  scope. The caller's token must also carry `data-model-management-api` and
  `cross-dataset-discovery-api`, as it is forwarded to DMM and cross-dataset discovery.
- Gateway API (`dg-app-api`): `GET /api/principal/me/context-grants/dataset`, available
  since v0.0.20.
- DMM `GET /api/v1/dataset/get/{id}?format=croissant`, cross-dataset discovery
  `POST /search/`.
- Kubernetes: the dataset storage PVC mounted read-only at `/s3`, and a read-only
  database user for the dataset databases (`DATABASE_USER`, `DATABASE_PASSWORD`).
