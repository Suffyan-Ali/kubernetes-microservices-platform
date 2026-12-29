#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PWD/.lab/bin:$PATH"
test -z "$(gofmt -l ./*.go)"
go mod verify
go vet ./...
go test -race -count=1 -v ./...
helm lint . --strict --kube-version 1.35.8
helm template parcel . -n parcel --kube-version 1.35.8 >.lab/rendered.yaml
helm template parcel . -n parcel --kube-version 1.35.8 --set worker.dedicatedPool=true >.lab/dedicated.yaml
helm template keda .lab/keda.tgz -n keda --include-crds --kube-version 1.35.8 >.lab/kedarender.yaml
helm template vpa .lab/vpa.tgz -n vpa --include-crds --kube-version 1.35.8 \
  --set admissionController.enabled=false --set updater.enabled=false >.lab/vparender.yaml
NODE_ROLE=ParcelExample CLUSTER_NAME=parcel-example AMI_ID=ami-00000000000000000 \
  SECURITY_GROUP=sg-00000000000000000 python3 eks/render.py >.lab/pool.yaml
python3 -m unittest -v
