# Changelog

Release notes per version. The GitHub Release of each tag shows its section, followed by
the commits since the previous tag and the issues of the milestone named like the tag.

## v1.1.0

### Breaking changes

- **The response of `POST /api/v1/answer` is the Gateway's `InDataExplore` model**, the
  one `POST /api/search/in-data-explore` returns today (dg-app-api
  `Model/InDataExplore.cs`), instead of the `execution` section. The Gateway can call
  this service in place of in-dataset discovery's `explore` and return the answer as
  it comes, and the UI reads it as it reads `in-data-explore`.
  - The agent's answer is one entry with a `markdown` result (`kind` 2), which the UI
    reads already; the Gateway's model needs that result type added.
  - A dataset that could not be used (no search grant, profile not readable) is a
    failed entry (`status` 1) with a `message` and the error as `error`. `status` is 0
    while one entry succeeded. The response is still 200.
  - `conversationId` is no longer returned: the Gateway keeps the conversation.

### Added

- **ERA5-Land questions go to in-dataset discovery, through DMM.** When the only dataset
  of a question is ERA5-Land, `POST /api/v1/answer` sends DMM an Analytical Pattern for
  it (`POST /api/v1/in-dataset-discovery/explore`) instead of running the agent. DMM
  calls in-dataset discovery's weather agent (`explore4ap`, ZHAW), which finds the
  places named in the question and writes SQL for the dataset's database; DMM then runs
  the query, stores the result and keeps the AP in its AP log. The answer is built
  as the Gateway's `InDataExplorationBuilder` builds it: the SQL in `process.sql`, every
  row in a `table` result (`kind` 1), the coordinates in `data.InputParams`. A question
  IDD cannot answer is a failed entry with IDD's `message`. Any other selection, with or
  without ERA5-Land, goes to the agent as before.
  - A dataset is ERA5-Land when its profile names the database `ERA5LAND_DATABASE`
    (`ds_era5_land`). All copies of the dataset on dev name it.
  - The grant check runs first, so a selection that is ERA5-Land only after datasets
    without a grant are left out also goes to IDD, with a failed entry for each of them.
  - The AP's User node is the caller's Keycloak id, so DMM's AP log finds it by user.
    Task, AP and operators get new ids on every question.
  - Off when `ERA5LAND_DATABASE` is empty. New settings: `ERA5LAND_DATABASE`,
    `ERA5LAND_TIMEOUT` (180 s).
  - New error code `IDD_ERROR` (424), with DMM's and IDD's errors in `causes`. A 401
    from DMM is a 401, a timeout is `504 ANSWER_TIMEOUT`. When DMM cannot run the query
    itself (HTTP 207), IDD's answer is still returned.
  - For a question on one dataset, the profile read for the ERA5-Land check is given to
    the agent, so DMM is asked for it once.
- **`steps` in the response of `POST /api/v1/answer`**: how the answer was found. One step
  per action: the plan, each tool call with its input and its output or error, and the
  answer with why the agent stopped. An ERA5-Land answer has one step, the call to
  in-dataset discovery. The Gateway's `InDataExplore` needs this
  field added to pass it on.

### Known issues

- In-dataset discovery v1.9.0's `explore4ap` does not answer within 300 s a question
  that is not about the weather, on ERA5-Land alone, so such a question ends in
  `504 ANSWER_TIMEOUT` (its `GET /explore` refuses it with `QUESTION_UNANSWERABLE`).

### Dependencies

- DMM `POST /api/v1/in-dataset-discovery/explore`, and behind it in-dataset discovery
  `POST /explore4ap` (v1.9.0). The caller's token is forwarded to DMM and by DMM to IDD,
  so it must carry the `in-dataset-discovery` audience too. IDD checks the dataset
  grant again.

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
