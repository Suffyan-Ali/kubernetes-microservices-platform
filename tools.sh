#!/usr/bin/env bash
# Linux amd64 binaries for validation. Nothing is installed system-wide.
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -sm)" == "Linux x86_64" ]] || { echo "Linux amd64 required"; exit 1; }
umask 077
mkdir -p .lab/bin
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
get() {
  curl -fsSL --retry 3 --max-time 200 "$1" -o "$tmp/$2"
  echo "$3  $tmp/$2" | sha256sum -c -
}
get https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64 kind \
  aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
get https://dl.k8s.io/release/v1.35.8/bin/linux/amd64/kubectl kubectl \
  874d5e72dbb819f43cff16bcd1e4f8bac5b7f2361fe1e55049b0a6c676fb0cbf
get https://get.helm.sh/helm-v3.19.2-linux-amd64.tar.gz helm.tgz \
  2114c9dea2844dce6d0ee2d792a9aae846be8cf53d5b19dc2988b5a0e8fec26e
get https://kedacore.github.io/charts/keda-2.21.2.tgz keda.tgz \
  29e054e2e65804f60c2dc988c0f0f3963217f36785051d558ef7933b806cb622
get https://charts.fairwinds.com/stable/vpa-5.2.3.tgz vpa.tgz \
  f682a37648344f12d2c12d1fecee2c234cfcfc74b1bcda6a9d0b249f36c7a8a7
get https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.2/components.yaml metrics.yaml \
  2c8b89d78dadd8e0b73c8d00a684d5e5e067f622616ef0f6af9b0278638cf504
get https://github.com/grafana/k6/releases/download/v2.4.0/k6-v2.4.0-linux-amd64.tar.gz k6.tgz \
  5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87
base=https://raw.githubusercontent.com/aws/karpenter-provider-aws/v1.16.0/pkg/apis/crds
get "$base/karpenter.sh_nodepools.yaml" np.yaml \
  4761f6a02b0aa1ba4e7d074f83c6e3f958d3d4260555ee5d3f254d6f30ea3230
get "$base/karpenter.k8s.aws_ec2nodeclasses.yaml" nc.yaml \
  8cdff73ebe8887f0f4a33e2869e2347a8e1b4f7731f07befd93d6a24e9bd6984
install -m 0700 "$tmp"/{kind,kubectl} .lab/bin/
install -m 0600 "$tmp"/{metrics.yaml,keda.tgz,vpa.tgz,np.yaml,nc.yaml} .lab/
tar xzf "$tmp/helm.tgz" -C .lab/bin --strip-components=1 linux-amd64/helm
tar xzf "$tmp/k6.tgz" -C .lab/bin --strip-components=1 k6-v2.4.0-linux-amd64/k6
