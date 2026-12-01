# Security

## Authentication

The answer endpoint accepts bearer tokens issued by the
[DataGEMS AAI](https://datagems-eosc.github.io/dg-aai) (Keycloak). It is switched on with
`ENABLE_AUTH=true`, the setting in every deployment; with `ENABLE_AUTH=false` (local runs)
the token is not checked.

| Check | Detail |
|---|---|
| Signature | Verified against the realm's keys (`{OIDC_ISSUER}/protocol/openid-connect/certs`), cached for one hour. Only asymmetric algorithms are accepted. |
| Issuer | `iss` must equal `OIDC_ISSUER`. |
| Expiry | `exp` is required and checked, with 30 seconds of leeway. |
| Audience | `aud` must contain `OIDC_AUDIENCE` (default `dg-chat-orchestrator`). An empty value skips this check. |
| Role | Realm roles must include `user` or `dg_user`, or a privileged role `dg_admin`, `dg_system`, `dg_dataset-curator`. |

These are the checks of dg-intent-disambiguation and of the dataset profiler's document
endpoints, with this service's audience.

| Outcome | Status |
|---|---|
| Missing token, bad signature, wrong issuer or audience, expired | `401` |
| Valid token without a user or privileged realm role | `403` |
| Signing keys cannot be fetched | `503` |

## Data Access: the Caller's Token

The service has no access of its own to datasets. As the dataset profiler does with MoMa,
it **forwards the caller's token** to DMM (`GET /api/v1/dataset/get/{id}`), and DMM passes
it on to MoMa, which applies the user's dataset permissions. A dataset the user may not
see is therefore not read, and does not reach the LLM.

DMM requires the audience `data-model-management-api`. The Gateway's token exchange with
the `datagems` scope adds it next to `dg-chat-orchestrator`.

With `ENABLE_AUTH=false`, a token sent anyway is forwarded unchecked; local runs against
the dev DMM need one.

## Secrets

The only secrets are the SCAYLE credentials (`SCAYLE_USERNAME`, `SCAYLE_PASSWORD`), from
the Vault path `athenarc/dg-chat-orchestrator` as the Secret
`dg-chat-orchestrator-app-secrets`. They are never logged nor put in error messages. For
local runs they live in an untracked `.env` file.

## Input and LLM

- Limits: question 4000 characters, 20 datasets, 100 passages of up to 20000 characters.
- The question and passages are user-controlled or document-controlled text and will reach
  the LLM. The agent must treat them as data, and its tools must only read: no tool may
  write data or call services with more rights than the caller.
- Question text is logged only at `DEBUG`.
