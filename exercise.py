"""Live traffic and acceptance checks for the default Parcel values."""
from contextlib import contextmanager
import csv
import json
import os
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.request

from lab import LAB, get, kubectl, require, wait_for

REPORT = LAB / "results.md"


def record(check, observed):
    print("PASS", check, observed, flush=True)
    with REPORT.open("a") as out:
        out.write(f"| {check} | {observed} |\n")


@contextmanager
def forward():
    path = LAB / "forward.log"
    with path.open("w") as stream:
        proc = subprocess.Popen(kubectl("-n", "parcel", "port-forward", "--address=127.0.0.1",
                                       "svc/parcel-web", ":8080"), stdout=stream, stderr=stream)
        try:
            def port():
                info = path.read_text()
                require(proc.poll() is None, info[-700:])
                return re.search(r"Forwarding from 127\.0\.0\.1:(\d+)", info)
            found = wait_for("local web tunnel", port, 35)
            yield "http://127.0.0.1:" + found.group(1)
        finally:
            proc.terminate()
            proc.wait(timeout=20)


def request(origin, path, code=200, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(origin + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            require(r.status == code, f"{path} expected {code}, got {r.status}")
            raw = r.read()
            return raw.decode() if path == "/" else json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code != code:
            raise
        return exc.read().decode()


def replicas():
    result = {}
    for d in get("deployments")["items"]:
        if d["metadata"]["name"] in ("parcel-api", "parcel-worker"):
            result[d["metadata"]["name"]] = (d["spec"]["replicas"], d.get("status", {}).get("readyReplicas", 0))
    return result["parcel-api"], result["parcel-worker"]


def idle():
    return replicas() == ((2, 2), (0, 0))


def budgets():
    def synced():
        pdb = {p["metadata"]["name"]: p["status"] for p in get("pdb")["items"]}
        return all(pdb["parcel-" + role].get("disruptionsAllowed") == allowed and
                   pdb["parcel-" + role].get("currentHealthy") == allowed + 1
                   for role, allowed in (("db", 0), ("web", 1), ("api", 1)))
    wait_for("PDBs synchronized", synced, 120)
    for role in ("api", "db"):
        pod = get("pods", "-l", "app=parcel-" + role)["items"][0]["metadata"]["name"]
        url = f"/api/v1/namespaces/parcel/pods/{pod}/eviction?dryRun=All"
        doc = {"apiVersion": "policy/v1", "kind": "Eviction", "metadata": {"name": pod, "namespace": "parcel"}}
        proc = subprocess.run(kubectl("create", "--raw", url, "-f", "-"), timeout=25, capture_output=True,
                              text=True, input=json.dumps(doc))
        if role == "api":
            require(proc.returncode == 0, proc.stderr)
        else:
            require(proc.returncode != 0 and "disruption budget" in proc.stderr.lower(), proc.stderr)
    record("Eviction API dry run", "API allowed, singleton database blocked")


def advice():
    vpa = get("vpa", "parcel-api")
    require(vpa["spec"]["updatePolicy"]["updateMode"] == "Off", "VPA must remain advisory")
    recs = vpa.get("status", {}).get("recommendation", {}).get("containerRecommendations", [])
    for r in recs:
        if r["containerName"] == "api" and {"cpu", "memory"} <= r["target"].keys():
            return r["target"]
    return None


def load(origin):
    key = "run-" + secrets.token_hex(6)
    body = {"id": key, "quantity": 300}
    path = "/api/stats?id=" + key
    require(request(origin, "/api/batches", 201, body) == body, "new batch rejected")
    require(request(origin, "/api/batches", 200, body) == body, "idempotent replay failed")
    request(origin, "/api/batches", 409, dict(body, quantity=299))
    first = request(origin, path)
    require(first["total"] == 300 and first["pending"] > 0, f"bad starting queue {first}")
    record("Retry safety", "201 new, 200 replay, 409 conflict, 300 rows")
    start = time.monotonic()
    peak_api, peak_worker, drained = 2, 0, None
    k6 = LAB / "k6.json"
    k6.unlink(missing_ok=True)
    env = dict(os.environ, ORIGIN=origin, CLIENTS="10", DURATION="105s")
    proc = subprocess.Popen(["k6", "run", "--quiet", "--no-usage-report", "load.js"], env=env)
    try:
        with (LAB / "timeline.csv").open("w") as stream:
            writer = csv.writer(stream)
            writer.writerow(["elapsed_s", "api_desired", "api_ready", "worker_desired", "worker_ready", "pending", "done"])
            while True:
                api, worker = replicas()
                s = request(origin, path)
                now = time.monotonic() - start
                require(s["total"] == s["pending"] + s["done"] == 300, f"Unexpected count {s}")
                require(2 <= api[0] <= 6 and 0 <= worker[0] <= 4, "Replica target outside limits")
                peak_api, peak_worker = max(peak_api, api[1]), max(peak_worker, worker[1])
                writer.writerow([round(now, 1), *api, *worker, s["pending"], s["done"]])
                stream.flush()
                print(f"{now:.1f}s  API {api}  worker {worker}  orders {s}", flush=True)
                if s["done"] == 300 and drained is None:
                    drained = now
                exit_code = proc.poll()
                if exit_code is not None:
                    require(exit_code == 0, f"k6 failed with exit code {exit_code}")
                    if drained is not None and api == (2, 2) and worker == (0, 0):
                        break
                require(now < 360, "Timed out waiting for drain and scale-in")
                time.sleep(5)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
    require(peak_api > 2, "No API scale-out observed")
    require(peak_worker > 1 and s["workers"] > 1, "No parallel queue processing observed")
    result = json.loads(k6.read_text())
    record("API ready replicas", f"2 → {peak_api} → 2")
    record("Worker ready replicas", f"0 → {peak_worker} → 0")
    record("Queue drained", f"300/300, {s['workers']} processors, first observed at {drained:.1f} s")
    record("k6 HTTP traffic", f"{result['requests']} requests, {result['rate']:.1f}/s, p95 {result['p95ms']:.1f} ms")
    record("k6 results", f"{result['errors']:.3%} HTTP failures, {result['correct']:.3%} correct responses")


def verify():
    REPORT.write_text("## Parcel · Live verification\n\n| Check | Observed |\n|---|---|\n")
    wait_for("idle deployment counts", idle, 210)
    budgets()
    with forward() as origin:
        require("Dispatch board" in request(origin, "/"), "Frontend did not load")
        require(request(origin, "/api/tour") == {"distance": 16156}, "Unexpected tour")
        record("Frontend and upstream", "HTML and route calculation verified")
        load(origin)
    target = wait_for("VPA recommendation", advice, 150)
    record("VPA target in Off mode", f"CPU {target['cpu']}, memory {target['memory']}")
    print("All live checks passed.")
