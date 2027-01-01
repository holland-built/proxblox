#!/usr/bin/env bash
# A small, explicit build context keeps local configuration out of both images.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(awk '/^version:/ {print $2}' hub-app/app.yaml)
out=hub-app/dist
mkdir -p "$out"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/scripts" "$stage/terraform" "$stage/hub-app/web"
cp hub-app/Dockerfile hub-app/.dockerignore niosx "$stage/"
cp terraform/*.tf terraform/.terraform.lock.hcl "$stage/terraform/"
cp -R hub-app/bin hub-app/practice-bin "$stage/hub-app/"
cp scripts/{deploy,check,teardown,list,probe}-niosx.sh scripts/{add-services.sh,lib.sh,portal.py,old-niosx.py,demo-niosx.py,change-niosx.py,site_network.py,site_office.py,site_check.py,site_lists.py,site_retag.py,site_retire.py,site_end.py,site_move.py,move_ha_group.py,demo-template.json} "$stage/scripts/"
cp hub-app/{server.py,hosts.py,practice.py,practice_host.py,icon.svg} "$stage/hub-app/"
for file in index.html app.js style.css inter.woff2; do
  if [ -f "hub-app/web/$file" ]; then cp "hub-app/web/$file" "$stage/hub-app/web/"; fi
done
printf '[\n' > "$stage/release.json"
for arch in arm64 amd64; do
  tag=proxblox:$version-$arch
  file=proxblox-$version-$arch.tar
  docker buildx build --platform linux/$arch --load --provenance=false -t "$tag" "$stage"
  [ "$(docker image inspect --format '{{.Architecture}}' "$tag")" = "$arch" ]
  docker image save -o "$out/$file" "$tag"
  size=$(wc -c < "$out/$file" | tr -d ' ')
  hash=$(shasum -a 256 "$out/$file" | awk '{print $1}')
  if [ "$arch" = amd64 ]; then printf ',\n' >> "$stage/release.json"; fi
  printf '  {"file":"%s","arch":"%s","size":%s,"sha256":"%s"}' "$file" "$arch" "$size" "$hash" >> "$stage/release.json"
done
printf '\n]\n' >> "$stage/release.json"
mv "$stage/release.json" "$out/"
cat "$out/release.json"
