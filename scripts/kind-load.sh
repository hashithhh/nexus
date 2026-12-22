#!/usr/bin/env bash
# Import only the node platform, excluding unrelated multi-arch attestations.
set -euo pipefail
cluster=${KIND_CLUSTER:-nexus}
nodes=$(kind get nodes --name "$cluster")
test -n "$nodes"
if [ "$#" = 0 ]; then set -- nexus-api:dev nexus-gateway:dev; fi
for node in $nodes; do
  platform=$(docker exec "$node" sh -c 'dpkg --print-architecture')
  for image in "$@"; do
    docker image save --platform "linux/$platform" "$image" |
      docker exec -i "$node" ctr -n k8s.io images import --local --platform "linux/$platform" -
    docker exec "$node" crictl inspecti "$image" >/dev/null
  done
done
