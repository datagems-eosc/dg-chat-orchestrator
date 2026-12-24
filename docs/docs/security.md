# Security

## Authentication

The answer endpoint accepts bearer tokens issued by the
[DataGEMS AAI](https://datagems-eosc.github.io/dg-aai) (Keycloak). Authentication is on by default (`ENABLE_AUTH=true`), as in every
deployment. `ENABLE_AUTH=false` is for local runs only: the token and the dataset grants
are not checked, and the service logs a warning at startup.

| Check | Detail |
|---|---|
| Signature | Verified against the realm's keys (`{OIDC_ISSUER}/protocol/openid-connect/certs`), cached for one hour. Only asymmetric algorithms are accepted. |
| Issuer | `iss` must equal `OIDC_ISSUER`. |
| Expiry | `exp` is required and checked, with 30 seconds of leeway. |
| Audience | `aud` must contain `OIDC_AUDIENCE` (default `dg-chat-orchestrator`). An empty value skips this check. |
| Role | Realm roles must include `dg_user`, or a privileged role `dg_admin`, `dg_system`, `dg_dataset-curator` ([DataGEMS AAI static roles](https://datagems-eosc.github.io/dg-aai/latest/security/)). |

These are the checks of dg-intent-disambiguation and of the dataset profiler's document
endpoints, with this service's audience.

| Outcome | Status |
|---|---|
| Missing token, bad signature, wrong issuer or audience, expired | `401` |
| Valid token without `dg_user` or a privileged realm role | `403` |
| Signing keys cannot be fetched | `503` |

## Authorization: Dataset Context Grants

Answering a question reads a dataset's content and returns only the answer, as a content
search does. So, as in cross-dataset discovery, a selected dataset is used only when the
caller holds a **search grant** on it: `dg_ds-search` or `dg_ds-power-search`.

| Caller | Check |
|---|---|
| `dg_admin`, `dg_system` | None: these roles hold no context grants and may use any dataset |
| `dg_user`, `dg_dataset-curator` | The context roles on each selected dataset, read from the Gateway API (`GET {GATEWAY_API_URL}/api/principal/me/context-grants/dataset?id=...`) with the caller's token. They include the grants of the caller's groups. `dg_dataset-curator` covers processing operations, not search |

- A dataset without a search grant is left out before anything about it is read, and
  returned as failed entries with `error.code` `DATASET_NOT_ALLOWED`. The answer uses the others.
- When no selected dataset is left, the request gets `403 NO_DATASET_ALLOWED`.
- When the Gateway cannot be asked, the request gets `424 GATEWAY_ERROR`: an outage is
  not reported as missing permissions, and no dataset is read.

The check is needed because DMM alone is not enough: it returns a dataset's profile to
callers who hold no grant on it, and `tabular_qa` then reads the dataset's files and
database with the service's own read-only access.

## Data Access: the Caller's Token

Profiles are read from DMM (`GET /api/v1/dataset/get/{id}`) with the **caller's token**,
and passages are searched in cross-dataset discovery with the same token, which searches
only datasets the caller may search.

Table data is read with the service's own access, after the grant check: the dataset
files from the storage mounted read-only at `/s3`, and the dataset databases as a
read-only database user (`DATABASE_USER`). Only the datasets that passed the check are
attached, read-only, to a DuckDB connection per request.

DMM requires the audience `data-model-management-api`, cross-dataset discovery
`cross-dataset-discovery-api`. The Gateway's token exchange with the `datagems` scope
adds both next to `dg-chat-orchestrator`.

With `ENABLE_AUTH=false`, a token sent anyway is forwarded unchecked; local runs against
the dev DMM need one.

## Secrets

All secrets come from the Vault path `athenarc/dg-chat-orchestrator`, as the Secret
`dg-chat-orchestrator-app-secrets`:

| Key | Used as | For |
|---|---|---|
| `SCAYLE_USERNAME`, `SCAYLE_PASSWORD` | the same names | The SCAYLE LLM API |
| `DB_USER`, `DB_PASS` | `DATABASE_USER`, `DATABASE_PASSWORD` | The read-only user of the dataset databases |

They are never logged nor put in error messages. For local runs they live in an untracked
`.env` file.

## Input and LLM

- Limits: question 4000 characters, 20 datasets, 100 passages of up to 20000 characters.
- The question and passages are user-controlled or document-controlled text and will reach
  the LLM. The agent must treat them as data, and its tools must only read: no tool may
  write data or call services with more rights than the caller.
- Question text is logged only at `DEBUG`.
