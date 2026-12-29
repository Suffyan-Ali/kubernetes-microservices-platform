"""Build and operate one private kind cluster. Run from a dedicated Linux Docker host."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
LAB = ROOT / ".lab"
STATE = LAB / "cluster"
CONFIG = LAB / "config"
NODE = "kindest/node:v1.35.8@sha256:07b2536e30b803ed61d1677a79df6115f798ce64c80f9e22f6ed45afd09323c0"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, capture=False, timeout=480, data=None):
    if not capture:
        print("+", *args, flush=True)
    return subprocess.run(args, check=True, text=True, input=data, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout


def name():
    value = STATE.read_text().strip()
    require(re.fullmatch("parcel-[0-9a-f]{10}", value), "Invalid cluster name")
    return value


def kubectl(*args):
    return ["kubectl", "--kubeconfig", CONFIG, "--context", "kind-" + name(), *args]


def k(*args, **kwargs):
    return run(*kubectl(*args), **kwargs)


def get(*args):
    return json.loads(k("-n", "parcel", "get", *args, "-o", "json", capture=True, timeout=25))


def wait_for(label, probe, seconds):
    deadline = time.monotonic() + seconds
    while True:
        value = probe()
        if value:
            print("Ready:", label, flush=True)
            return value
        require(time.monotonic() < deadline, "Timed out waiting for " + label)
        time.sleep(5)


def add_chart(ns, *opts):
    run("helm", "install", ns, LAB / (ns + ".tgz"), "-n", ns, "--create-namespace",
        "--kubeconfig", CONFIG, "--wait", "--timeout", "6m", *opts)


def up():
    require(not STATE.exists() and not CONFIG.exists(), "Existing lab detected. Use down first.")
    run("docker", "info", capture=True)
    run("env", "CGO_ENABLED=0", "go", "build", "-trimpath", "-o", LAB / "parcel", ".")
    cluster = "parcel-" + secrets.token_hex(5)
    image = "parcel.local/app:" + cluster
    with STATE.open("x") as out:
        out.write(cluster)
    spec = {"kind": "Cluster", "apiVersion": "kind.x-k8s.io/v1alpha4",
            "nodes": [{"role": "control-plane"}, {"role": "worker"}, {"role": "worker"}]}
    (LAB / "kind.json").write_text(json.dumps(spec))
    run("docker", "build", "-t", image, ".")
    run("kind", "create", "cluster", "--name", cluster, "--kubeconfig", CONFIG, "--config",
        LAB / "kind.json", "--image", NODE, "--wait", "180s", timeout=600)
    run("kind", "load", "docker-image", image, "--name", cluster)
    k("wait", "nodes", "--all", "--for=condition=Ready", "--timeout=180s")
    # Trust exception for kubelet serving certificates on this disposable kind network.
    manifest = (LAB / "metrics.yaml").read_text()
    marker = "- --metric-resolution=15s"
    require(manifest.count(marker) == 1, "Unexpected metrics-server layout")
    k("apply", "-f", "-", data=manifest.replace(marker, marker + "\n        - --kubelet-insecure-tls"))
    k("-n", "kube-system", "rollout", "status", "deployment/metrics-server", "--timeout=240s")
    add_chart("vpa", "--set", "admissionController.enabled=false", "--set", "updater.enabled=false",
              "--set", "recommender.extraArgs.recommender-interval=15s")
    add_chart("keda")
    k("wait", "--for=condition=Available", "apiservice/v1beta1.external.metrics.k8s.io", "--timeout=150s")
    k("create", "namespace", "parcel")
    k("label", "namespace", "parcel", "pod-security.kubernetes.io/enforce=restricted",
      "pod-security.kubernetes.io/enforce-version=v1.35")
    secret = {"apiVersion": "v1", "kind": "Secret",
              "metadata": {"name": "parcel-credentials", "namespace": "parcel"},
              "stringData": {role: secrets.token_hex(24) for role in ("admin", "api", "worker", "scaler")}}
    k("create", "-f", "-", data=json.dumps(secret))
    run("helm", "install", "parcel", ".", "-n", "parcel", "--set-string", "image=" + image,
        "--wait", "--timeout", "6m", "--kubeconfig", CONFIG)
    k("-n", "parcel", "wait", "scaledobject/parcel-worker", "--for=condition=Ready", "--timeout=180s")
    k("-n", "parcel", "get", "pods,svc,hpa,pdb,vpa")


def verify_cluster():
    nodes = json.loads(k("get", "nodes", "-o", "json", capture=True))["items"]
    seen = {n["metadata"]["name"] for n in nodes}
    require(seen == {name() + part for part in ("-control-plane", "-worker", "-worker2")}, "Unexpected nodes")


def down():
    if not STATE.exists():
        return
    cluster = name()
    run("kind", "delete", "cluster", "--name", cluster, "--kubeconfig", CONFIG)
    image = "parcel.local/app:" + cluster
    if run("docker", "image", "ls", "-q", image, capture=True).strip():
        run("docker", "image", "rm", image)
    CONFIG.unlink(missing_ok=True)
    STATE.unlink()


def configure():
    os.chdir(ROOT)
    os.umask(0o077)
    os.environ["PATH"] = str(LAB / "bin") + os.pathsep + os.environ["PATH"]
    os.environ["KUBECONFIG"] = str(CONFIG)


if __name__ == "__main__":
    configure()
    match sys.argv[1:]:
        case ["up"]:
            up()
        case ["test"]:
            from exercise import verify
            verify_cluster()
            verify()
        case ["k", *args]:
            k(*args, timeout=None)
        case ["down"]:
            down()
        case _:
            sys.exit("usage: python3 lab.py up / test / k KUBECTL_ARGS / down")
