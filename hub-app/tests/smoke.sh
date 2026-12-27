#!/usr/bin/env bash
# The checks for a first Hub handover. Run after committing the app, from a Mac with Docker.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
name=proxblox-hubapp-smoke-$$-$RANDOM
volume=$name-data
container=
cleanup() {
  if [ -n "$container" ]; then docker rm -f "$container" >/dev/null; fi
  if [ -n "${created:-}" ]; then docker volume rm "$volume" >/dev/null; fi
  rm -rf "$work"
}
trap cleanup EXIT
git archive HEAD hub-app scripts terraform niosx | tar -xf - -C "$work"
cd "$work"
hub-app/build.sh
version=$(awk '/^version:/ {print $2}' hub-app/app.yaml)
image=proxblox:$version
echo '1 passed. Both images built from the commit'
run() {
  container=$(docker run -d --name "$name" --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges "$@")
}
remove() {
  docker rm -f "$container" >/dev/null
  container=
}
for arch in arm64 amd64; do
  run --platform linux/$arch --tmpfs /data:uid=10001 -p 127.0.0.1:18080:8080 "$image-$arch"
  for _ in {1..60}; do
    if curl -fs http://127.0.0.1:18080/healthz | grep -q '"ok": true'; then break; fi
    sleep .5
  done
  curl -fsS http://127.0.0.1:18080/healthz
  curl -fsS http://127.0.0.1:18080/ > "$work/page"
  curl -fsS http://127.0.0.1:18080/api/state | grep -q '"key": "missing".*Portal'
  echo " $arch started without a key and returned setup help"
  docker cp "$container:/app" "$work/image-$arch"
  docker logs "$container" > "$work/$arch.log" 2>&1
  # The pinned Python base publishes its signing fingerprint as a 40-digit ENV GPG_KEY.
  docker history --no-trunc --format '{{.CreatedBy}}' "$image-$arch" |
    sed -E 's/^ENV GPG_KEY=[A-F0-9]{40}$/Python signing fingerprint/' > "$work/$arch.history"
  remove
done
echo '2 not tried in a browser. Health, page and missing key API passed'
created=$(docker volume create "$volume")
practice() {
  run --platform linux/arm64 --network none -e HUB_DEMO=1 -v "$volume:/data" "$image-arm64"
}
check() {
  docker exec -i "$container" python3 - "$1" < hub-app/tests/smoke.py
}
practice
# Starting a service must work without a download, a home folder or a writable image.
# Only on this Mac's own kind of processor: the provider crashes under emulation.
docker exec "$container" bash -ec 'mkdir /tmp/t; cp /app/terraform/*.tf /app/terraform/.terraform.lock.hcl /tmp/t; cd /tmp/t
  echo "{\"x-1\":{\"pool_id\":\"infra/pool/p1\",\"services\":[\"dns\"]}}" > hosts.json
  HOME=/tmp TF_VAR_infoblox_api_key=made-up TF_VAR_hosts_file=/tmp/t/hosts.json tofu plan -no-color | grep -q "1 to add"; rm -r /tmp/t
  until [ -f /data/practice/terraform/terraform.tfstate ]; do sleep .2; done; cd /data/practice/terraform; tofu state list'
echo 'tofu and its provider work offline, read-only and as a normal user'
check save
docker logs "$container" > "$work/save.log" 2>&1
remove
practice
check replace &
job=$!
docker exec "$container" python3 -c '
import json, pathlib, time
for _ in range(300):
    if any(len(json.loads(p.read_text())["made"]) >= 2 for p in pathlib.Path("/data/practice/runs").glob("bulk-*.json")):
        break
    time.sleep(.05)
else:
    raise RuntimeError("Bulk job did not start")'
start=$SECONDS
docker stop --time 10 "$container" >/dev/null
wait "$job" || true
elapsed=$((SECONDS-start))
echo "Stopped in $elapsed seconds"
[ "$elapsed" -lt 10 ]
docker logs "$container" > "$work/stop.log" 2>&1
remove
practice
check recover
docker logs "$container" > "$work/recover.log" 2>&1
remove
echo '6, 7 do not apply. First version'
echo '8 not tried here. Run the browser suite separately'
if command -v gitleaks >/dev/null; then
  # Scan the extracted application of both images, not two opaque tar archives.
  mkdir "$work/scan"
  mv hub-app/dist "$work/archives"
  mv hub-app scripts terraform niosx image-* ./*.history ./*.log "$work/scan/"
  gitleaks dir --redact --no-banner "$work/scan"
  if grep -ERi '([[:alnum:]]+@[^ ]+\.(com|org)|BEGIN .*PRIVATE KEY|https?://(192\.168\.|10\.))' scan/image-* scan/*.log; then
    echo '9 failed. Review the suspected private data'
    exit 1
  fi
  echo '9 automated scan passed. Review names and screenshot separately'
else
  echo '9 not tried. Install gitleaks on the build Mac for this check'
fi
