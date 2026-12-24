# Deployment

The service runs on the DataGEMS Kubernetes clusters at SCAYLE, namespace `athenarc`,
under the path `/dg-chat-orchestrator`.

| | Dev | Prod |
|---|---|---|
| Repository | `dg-chat-orchestrator-deployment-dev` | `dg-chat-orchestrator-deployment-prod` |
| URL | `https://datagems-dev.scayle.es/dg-chat-orchestrator` | `https://app.datagems.eu/dg-chat-orchestrator` |
| SCAYLE | dev proxy, no TLS verification | `https://chat.scayle.es/api` |
| AAI realm | `dev` | `app` |
| Gateway API (grants) | `https://datagems-dev.scayle.es/gw` | `https://app.datagems.eu/gw` |
| DMM | in-cluster Service `data-model-management-service.univr:5000` | the same |
| Cross-dataset discovery | in-cluster Service `cross-dataset-discovery-api-service.athenarc:8000` | the same |
| Dataset storage | PVC `dg-s3-dev-pvc-athenarc` at `/s3`, read-only | PVC `dg-s3-prod-pvc-athenarc` |

## Image

`ghcr.io/datagems-eosc/dg-chat-orchestrator:vX.Y.Z`, built by GitHub Actions when a `v*`
tag is pushed. The image runs as a non-root user (uid 10001) with a read-only root file
system and listens on port 8000.

## Before the First Deploy

Requested through the [project-sms](https://github.com/datagems-eosc/project-sms) tickets:

1. **Vault**: path `athenarc/dg-chat-orchestrator` (kv-v2 mount `kvv2`) on each cluster's
   Vault, with `SCAYLE_USERNAME` and `SCAYLE_PASSWORD` (the same as
   dg-intent-disambiguation), and `DB_USER` and `DB_PASS`, the read-only user of the
   dataset databases (the same as cross-dataset discovery).
2. **AAI**: a Keycloak client and audience `dg-chat-orchestrator`, in the `datagems`
   client scope, in the `dev` and `app` realms.
3. **Image**: push the release tag (`v1.0.0` for the first release) in this repository.
   The release workflow runs the tests, publishes the image and the GitHub Release.

Then run the deploy script of the deployment repository.

## Releases

A release follows the DataGEMS release process (dg-feature-tracking#7): a SemVer tag
`vX.Y.Z` with a milestone of the same name and a `CHANGELOG.md` section, the image tagged
like the git tag, and deployment only through the deployment repositories. Dev is
updated after each release; prod only as part of a platform release. See
[Maintenance](maintenance.md#release).

## What the Pod Needs

`tabular_qa` reads the datasets' table files and, for each request, loads them into DuckDB
databases in a folder of its own, deleted when the answer is done. So the pod needs:

| | Why | In the deployment |
|---|---|---|
| The dataset storage at `/s3`, **read-only** | The table files (`DATA_ROOT`, default `/s3`); the service never writes there | The organisation's S3 PVC (e.g. `dg-s3-dev-pvc-athenarc`) mounted at `/s3` with `readOnly: true` |
| A writable `/tmp` | The per-request DuckDB databases (`TABLE_WORK_DIR`, default under `/tmp`); the root file system is read-only | An `emptyDir` volume at `/tmp`, e.g. `sizeLimit: 2Gi` |
| Memory | DuckDB, with table files of up to `MAX_TABLE_FILE_MB` (300 MB) | A limit of about 2 Gi |
| Database credentials | Datasets stored in PostgreSQL; without them those datasets fail with a clear message | `DATABASE_USER` and `DATABASE_PASSWORD`, from the Vault keys `DB_USER` and `DB_PASS` |
| Not running on worker01 (dev) | Profiles name the dataset databases by the NodePorts of `172.16.59.5`, and SCAYLE is reached through a NodePort on the same node; a pod on that node cannot reach its own NodePorts | A node affinity that excludes `srv-prj-dg-k8s-worker01`, as dg-intent-disambiguation does |

```yaml
      volumes:
        - name: s3-volume
          persistentVolumeClaim:
            claimName: dg-s3-dev-pvc-athenarc
        - name: tmp
          emptyDir:
            sizeLimit: 2Gi
      containers:
        - name: dg-chat-orchestrator-api
          volumeMounts:
            - name: s3-volume
              mountPath: /s3
              readOnly: true
            - name: tmp
              mountPath: /tmp
          resources:
            limits:
              memory: "2Gi"
```

## Probes

| Probe | Path | Depends on |
|---|---|---|
| Liveness | `/` | nothing |
| Readiness | `/monitoring/ready` | nothing |

Neither depends on SCAYLE, DMM or cross-dataset discovery. `/monitoring/health-check`
reports all three and always returns 200.
