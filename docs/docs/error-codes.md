# Status & Error Codes

| Status Code | Description |
|---|---|
| 200 | OK. An answer was produced. Datasets whose profiles could not be read are listed as failed `load_profile` steps, not as errors. |
| 401 | Unauthorized. Authentication is enabled and the token is missing, expired, wrongly signed, has the wrong issuer, or lacks the `dg-chat-orchestrator` audience. |
| 403 | Forbidden. The token is valid but has none of the realm roles `user`, `dg_user`, `dg_admin`, `dg_system`, `dg_dataset-curator`. |
| 422 | Unprocessable Entity. The body failed validation: blank or overlong `question`, missing or empty `dataset_ids`, more than 20 datasets or 100 chunks, an id that is not a UUID, a chunk without `content` or `dataset_id`. |
| 500 | Internal Server Error. An unexpected error occurred in the service. |
| 503 | Service Unavailable. The AAI signing keys could not be fetched, so the token could not be checked. Retry shortly. |

## Datasets That Cannot Be Read

Each dataset's profile is read from DMM with the caller's token. When DMM refuses or fails,
the dataset is left out of the answer and a step like this one is returned:

```json
{"action": "load_profile", "status": "failed", "dataset_id": "...", "detail": "Not allowed to read this dataset.", "latency_ms": 42}
```

| DMM answer | `detail` |
|---|---|
| 401, 403 | Not allowed to read this dataset. |
| 404 | Dataset not found. |
| other status, unreachable, unreadable payload | The dataset's profile could not be loaded. |

The DMM status and error are logged at `WARNING` with the request's correlation id.
