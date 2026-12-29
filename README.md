# Kubernetes Microservices & Autoscaling Platform

[![Autoscaling verification](https://github.com/Suffyan-Ali/kubernetes-microservices-platform/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/Suffyan-Ali/kubernetes-microservices-platform/actions/workflows/verify.yml)

**Project 08 of 10 · Suffyan Ali · Kubernetes engineering portfolio**

**What happens when customers stop sending requests but 300 orders still need processing?**

Parcel is a Go dispatch application with a web dashboard, route calculation API, PostgreSQL queue and background workers. The API scales with CPU demand. Workers start when orders arrive and return to zero once the queue drains.

[Architecture](docs/architecture.md) · [Ubuntu deployment](docs/quickstart.md) · [Test guide](docs/testing.md) · [Operations](docs/operations.md) · [Capacity and EKS](docs/capacity.md)

![Parcel request flow, worker transactions and persistent storage](docs/architecture.svg)

## Evidence from a real cluster

The [first verified GitHub Actions run](https://github.com/Suffyan-Ali/kubernetes-microservices-platform/actions/runs/52454520005) used three kind nodes and completed the following checks. Open the run summary for the measured replica peaks, throughput, latency, drain time and VPA recommendations.

| Experiment | Verified result |
| --- | --- |
| Retry the same batch concurrently | Eight submissions produced one batch. A mismatched retry was rejected. |
| Exercise the Kubernetes eviction API | One API eviction was permitted in dry run and the singleton database eviction was blocked. |
| Run k6 for 105 seconds | API replicas increased beyond two and returned to two. The HTTP thresholds passed. |
| Queue 300 orders | Multiple processors completed all 300 items and the workers returned to zero. |
| Check VPA advice | The recommender supplied CPU and memory targets without changing the running containers. |

![CPU HPA, KEDA queue depth, VPA resource recommendations and the optional EKS node pool](docs/scaling.svg)

## Run on Ubuntu

Use a Linux x86-64 Docker host, Go 1.25 or newer, Python 3.12 with venv, curl, Git and a compiler. Check the [prerequisites](docs/quickstart.md) first.

```bash
git clone https://github.com/Suffyan-Ali/kubernetes-microservices-platform.git
cd kubernetes-microservices-platform
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
bash tools.sh
bash check.sh
bash database-test.sh
python3 -u lab.py up
python3 -u lab.py test
cat .lab/results.md
```

Open the [dispatch board](docs/quickstart.md#6-use-the-dispatch-board) to queue another batch. Run `python3 lab.py down` when finished. The lab stores only synthetic orders and removes its database with the cluster.

## Review the implementation

- [Application](main.go) and [database schema](init.sql) show idempotent submission, transaction boundaries, scoped logins and concurrent consumers.
- [Helm values](values.yaml), [scaling rules](templates/scaling.yaml) and [budgets](templates/budgets.yaml) separate workload demand from disruption controls.
- [Verification harness](exercise.py) records desired and Ready counts and tests the return to idle. [Load script](load.js) measures both HTTP success and response correctness.
- [Karpenter resources](eks/pool.yaml) define an optional worker pool with dedicated placement. CI validates the provider schemas. AWS instances are outside the live test.

At idle, the default application requests 300m CPU and 256 MiB of memory across its Pods. At the configured maximum it requests 700m and 512 MiB. These are scheduler reservations. The [capacity guide](docs/capacity.md) explains the additional evidence needed to estimate a bill.

This is an isolated, single-host demonstration with a singleton database and a local HTTP tunnel. The architecture guide covers production changes for availability, storage, identity and transport security.

[Previous project · Advanced Kubernetes Networking & Service Mesh](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh) · [Suffyan Ali on GitHub](https://github.com/Suffyan-Ali)
