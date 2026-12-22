#!/usr/bin/env bash
# Examples for reading datasets from the DataGEMS dev platform: DMM, MoMa and the Gateway.
#
# Usage: scripts/dmm-examples.sh <command> [args]     (run without a command for the list)
#
# Needs curl and jq. Every call uses a dev user token (password grant, client
# swagger-client, scope "openid datagems"). That token already carries the audiences of
# DMM, MoMa and the Gateway. DMM passes it to MoMa, which applies that user's dataset
# permissions, so you see exactly what the user sees. Tokens live 5 minutes; the script
# gets a fresh one on every run.
#
# Another user:      DG_USER=<user> DG_PASSWORD=<password> scripts/dmm-examples.sh ids
# Another DMM base:  DMM_URL=http://localhost:5000/api/v1 scripts/dmm-examples.sh ids
set -euo pipefail

# ---- Dev credentials: set DG_USER / DG_PASSWORD in the environment, never commit them --
DG_USER="${DG_USER:-dg-user-admin}"
DG_PASSWORD="${DG_PASSWORD:-CHANGE_ME}"

# ---- Endpoints -------------------------------------------------------------------------
HOST="${DG_HOST:-https://datagems-dev.scayle.es}"
TOKEN_URL="${TOKEN_URL:-$HOST/oauth/realms/dev/protocol/openid-connect/token}"
DMM_URL="${DMM_URL:-$HOST/dmm/api/v1}"
MOMA_URL="${MOMA_URL:-$HOST/moma2/v1/api}"
GW_URL="${GW_URL:-$HOST/gw/api}"
ORCH_URL="${ORCH_URL:-http://localhost:8000}"   # a local dg-chat-orchestrator (make run)

die() { echo "error: $*" >&2; exit 1; }
command -v jq >/dev/null || die "jq is required"

token() {
  [[ "$DG_PASSWORD" == CHANGE_ME ]] && die "set DG_PASSWORD (and DG_USER) in the environment"
  local body
  body=$(curl -sS --fail-with-body --max-time 20 "$TOKEN_URL" \
    --data-urlencode grant_type=password --data-urlencode client_id=swagger-client \
    --data-urlencode "username=$DG_USER" --data-urlencode "password=$DG_PASSWORD" \
    --data-urlencode 'scope=openid datagems') || die "token request failed: $body"
  jq -r .access_token <<<"$body"
}

TOKEN=""
auth() { [[ -n "$TOKEN" ]] || TOKEN=$(token); }

# Calls with the bearer token. On a 4xx/5xx they print the status and body to stderr and fail.
call() {
  auth
  local out code
  out=$(curl -sS --max-time 300 -w '\n%{http_code}' -H "Authorization: Bearer $TOKEN" "$@") || die "request failed"
  code=${out##*$'\n'}
  out=${out%$'\n'*}
  (( code < 400 )) || die "HTTP $code: $out"
  printf '%s\n' "$out"
}
get() { call "$@"; }
post_json() { call -X POST -H 'Content-Type: application/json' -d "$2" "$1"; }  # url json

# The sc:Dataset node of each graph in a DMM search response.
JQ_DATASETS='.datasets[].nodes[] | select(.labels | index("sc:Dataset"))'

# Pages through DMM search (100 per page, the MoMa maximum). Extra query string in $1.
search_all() {
  local extra="${1:-}" offset=0 page total
  while :; do
    page=$(get "$DMM_URL/dataset/search?count=100&offset=$offset&properties=name&properties=status$extra")
    jq -c "$JQ_DATASETS" <<<"$page"
    total=$(jq -r .total <<<"$page")
    offset=$((offset + 100))
    (( offset < total )) || break
  done
}

usage() {
  cat <<'EOF'
Token and identity
  token                     Print a fresh access token (for curl, Postman, LIVE_DMM_TOKEN)
  whoami                    Token claims (user, roles, audiences) and the Gateway's view of the user

Listing datasets (DMM /dataset/search, only what this user may see)
  ids [status]              All dataset ids, one per line. status: ready | loaded | staged
  list [status]             id, status and name, tab-separated
  count [status]            How many datasets this user sees
  search <text>             Free-text search over name, headline, keywords, description
  by-type <type>            Datasets with a node of this type: CSV, Table, RelationalDatabase,
                            TextSet, ImageSet, Column, cr:FileObject, cr:FileSet, cr:Field
                            (PDF fails today: MoMa rejects it. Use by-mime application/pdf)
  by-mime <mime>            Datasets with files of this MIME type, e.g. text/csv, application/pdf

One dataset
  get <id>                  Profile as MoMa's PG-JSON graph (nodes + edges), the default format
  croissant <id>            Profile as Croissant JSON-LD (format=croissant), what the orchestrator reads
  summary <id>              Name, status, node labels, files and record sets, at a glance
  files <id>                Files (Croissant distribution): name, format, size, contentUrl
  columns <id>              Record sets and their columns (Croissant recordSet/field)
  sample <id> [recordSet]   First sample values per column
  moma <id>                 The same graph straight from MoMa (no DMM)
  links <id>                Dataset-linking elements of the dataset
  aplogs <id>               Analytical-pattern logs that touched the dataset (last 20)

Bulk
  dump <dir> [status]       Save every dataset's Croissant profile as <dir>/<id>.json

Other services
  gw-list [n]               First n datasets through the Gateway (as the UI lists them)
  answer <question> <id>... Ask a local dg-chat-orchestrator (ORCH_URL), forwarding the token
EOF
}

cmd="${1:-}"; shift || true

# One token per run, fetched here so command substitutions (subshells) reuse it.
case "$cmd" in
  whoami|ids|list|count|search|by-type|by-mime|get|croissant|summary|files|columns|sample|moma|links|aplogs|dump|gw-list|answer)
    auth ;;
esac

case "$cmd" in
  token)
    token ;;

  whoami)
    auth
    cut -d. -f2 <<<"$TOKEN" | tr '_-' '/+' | { base64 -d 2>/dev/null || true; } \
      | jq '{user: .preferred_username, sub, realm_roles: .realm_access.roles, aud, expires_in_s: (.exp - now | floor)}'
    get "$GW_URL/principal/me" | jq . ;;

  ids)
    search_all "${1:+&status=$1}" | jq -r .id ;;

  list)
    search_all "${1:+&status=$1}" | jq -r '[.id, (.properties.status // ""), (.properties.name // "")] | @tsv' ;;

  count)
    get "$DMM_URL/dataset/search?count=1${1:+&status=$1}" | jq .total ;;

  search)
    [[ $# -ge 1 ]] || die "usage: search <text>"
    get -G "$DMM_URL/dataset/search" --data-urlencode "like=$*" \
      --data-urlencode count=50 --data-urlencode properties=name --data-urlencode properties=status \
      | jq -r "$JQ_DATASETS | [.id, (.properties.status // \"\"), (.properties.name // \"\")] | @tsv" ;;

  by-type)
    [[ $# -eq 1 ]] || die "usage: by-type <type>"
    get -G "$DMM_URL/dataset/search" --data-urlencode "types=$1" --data-urlencode count=100 \
      --data-urlencode properties=name \
      | jq -r "$JQ_DATASETS | [.id, (.properties.name // \"\")] | @tsv" ;;

  by-mime)
    [[ $# -eq 1 ]] || die "usage: by-mime <mime>"
    get -G "$DMM_URL/dataset/search" --data-urlencode "mimeTypes=$1" --data-urlencode count=100 \
      --data-urlencode properties=name \
      | jq -r "$JQ_DATASETS | [.id, (.properties.name // \"\")] | @tsv" ;;

  get)
    [[ $# -eq 1 ]] || die "usage: get <id>"
    get "$DMM_URL/dataset/get/$1" | jq .dataset ;;

  croissant)
    [[ $# -eq 1 ]] || die "usage: croissant <id>"
    get "$DMM_URL/dataset/get/$1?format=croissant" | jq .dataset ;;

  summary)
    [[ $# -eq 1 ]] || die "usage: summary <id>"
    graph=$(get "$DMM_URL/dataset/get/$1" | jq .dataset)
    cr=$(get "$DMM_URL/dataset/get/$1?format=croissant" | jq .dataset)
    jq -n --argjson g "$graph" --argjson c "$cr" '{
      name: $c.name, status: $c.status, license: $c.license, keywords: $c.keywords,
      node_labels: ([$g.nodes[].labels[]] | group_by(.) | map({(.[0]): length}) | add),
      files: [$c.distribution[]? | select(."@type" == "cr:FileObject") | "\(.name)  \(.encodingFormat // "?")  \(.contentSize // "?")"],
      record_sets: [$c.recordSet[]? | "\(.name)  (\(.field | length) columns)"]
    }' ;;

  files)
    [[ $# -eq 1 ]] || die "usage: files <id>"
    get "$DMM_URL/dataset/get/$1?format=croissant" \
      | jq -r '.dataset.distribution[]? | [."@type", .name, (.encodingFormat // ""), (.contentSize // ""), (.contentUrl // "")] | @tsv' ;;

  columns)
    [[ $# -eq 1 ]] || die "usage: columns <id>"
    get "$DMM_URL/dataset/get/$1?format=croissant" \
      | jq -r '.dataset.recordSet[]? | "\(.name):", (.field[]? | "  \(.name)\t\(.dataType // "")")' ;;

  sample)
    [[ $# -ge 1 ]] || die "usage: sample <id> [recordSet]"
    get "$DMM_URL/dataset/get/$1?format=croissant" \
      | jq -r --arg rs "${2:-}" '.dataset.recordSet[]? | select($rs == "" or .name == $rs)
          | "\(.name):", (.field[]? | "  \(.name)\t\((.sample // [])[:3] | map(tostring | .[:40]) | join(" | "))")' ;;

  moma)
    [[ $# -eq 1 ]] || die "usage: moma <id>"
    get "$MOMA_URL/datasets/$1" | jq . ;;

  links)
    [[ $# -eq 1 ]] || die "usage: links <id>"
    get "$DMM_URL/dataset-linking/list/$1" | jq . ;;

  aplogs)
    [[ $# -eq 1 ]] || die "usage: aplogs <id>"
    get -G "$DMM_URL/aplog/search" --data-urlencode "datasetId=$1" --data-urlencode limit=20 | jq . ;;

  dump)
    [[ $# -ge 1 ]] || die "usage: dump <dir> [status]"
    dir="$1"; mkdir -p "$dir"
    mapfile -t ids < <(search_all "${2:+&status=$2}" | jq -r .id)
    echo "saving ${#ids[@]} profiles to $dir" >&2
    n=0
    for id in "${ids[@]}"; do
      (( n++ % 20 == 0 )) && TOKEN=$(token)   # a dump outlasts one 5-minute token
      if get "$DMM_URL/dataset/get/$id?format=croissant" | jq .dataset >"$dir/$id.json"; then
        echo "ok      $id" >&2
      else
        echo "failed  $id" >&2; rm -f "$dir/$id.json"
      fi
    done ;;

  gw-list)
    post_json "$GW_URL/dataset/query" \
      "{\"project\":{\"fields\":[\"id\",\"name\"]},\"page\":{\"offset\":0,\"size\":${1:-10}},\"order\":{\"items\":[\"+name\"]}}" \
      | jq -r '.items[] | [.id, .name] | @tsv' ;;

  answer)
    [[ $# -ge 2 ]] || die "usage: answer <question> <dataset-id>..."
    q="$1"; shift
    body=$(jq -n --arg q "$q" '{question: $q, dataset_ids: $ARGS.positional}' --args "$@")
    post_json "$ORCH_URL/api/v1/answer" "$body" | jq . ;;

  ""|-h|--help|help)
    usage ;;

  *)
    usage >&2; die "unknown command: $cmd" ;;
esac
