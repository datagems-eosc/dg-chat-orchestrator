# Logging

Logs are structured with structlog: JSON lines in Kubernetes (`LOG_JSON=true`),
human-readable locally. uvicorn's and httpx's logs go through the same formatter.

## Fields on Every Request Log

| Field | Source |
|---|---|
| `DGCorrelationId` | The Gateway's `x-tracking-correlation` header, or a new UUID. Echoed in the response and **forwarded to DMM** |
| `ClientId`, `UserId` | `azp` and `sub` of the validated token, the Gateway's field names |

## Events

| Event | Level | Fields |
|---|---|---|
| `Starting Chat Orchestrator` | INFO | version, root path, mode, model, DMM URL, auth |
| `Request handled` | INFO | method, path, status, latency (not for probes) |
| `Answer produced` | INFO | mode, model, datasets, profiles loaded, tool calls, question length, latency |
| `Steps` | INFO | the steps as `name:status`, e.g. `plan:ok`, `tabular_qa:ok`, `answer:ok` (their content is in the response), latency. Questions answered by the agent only |
| `Request failed` | WARNING | status, error code, number of causes |
| `LLM call failed` | WARNING | error, SCAYLE status, whether it timed out |
| `Unhandled error` | ERROR | method, path, the exception (the response is a generic 500) |
| `Question` | DEBUG | the question text |
| `Dataset profile not loaded` | WARNING | dataset id, DMM status, error |
| `Token rejected` | WARNING | reason, status |
| `Health check completed` | INFO | the report |

The question text and the passages are never logged above `DEBUG`. Credentials and tokens
are never logged.
