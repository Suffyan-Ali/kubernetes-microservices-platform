# Run Parcel on Ubuntu

[Overview](../README.md) · [Architecture](architecture.md) · [Test design](testing.md) · [Runbook](operations.md) · [Capacity planning](capacity.md)

This guide creates a disposable Kubernetes cluster on one Linux machine. The application and database use synthetic orders. No AWS account, existing kubeconfig or registry push token is needed.

## 1. Prepare the machine

Use Ubuntu 24.04 on x86-64 with a local [Docker Engine](https://docs.docker.com/engine/install/ubuntu/) and [Go](https://go.dev/doc/install) 1.25 or newer. The CI workflow uses Go 1.27.5. For a laptop, start with 4 CPU cores, 12 GiB of available memory and 20 GiB free on the Docker volume. These are planning estimates. The nodes share the host kernel. Use a dedicated development host where running privileged kind containers is appropriate.

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates python3-venv build-essential
uname -sm
go version
python3 --version
docker context show
docker info --format '{{.ServerVersion}}'
df -h .
```

Expect `Linux x86_64`, Python 3.12 on Ubuntu 24.04 and a Docker server version. Confirm the Docker context points to your test machine. The workflow downloads modules, charts and container images over HTTPS. Check VPN and proxy settings if registry pulls fail.

## 2. Download and verify the toolchain

```bash
git clone https://github.com/Suffyan-Ali/kubernetes-microservices-platform.git
cd kubernetes-microservices-platform
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
bash tools.sh
```

[tools.sh](../tools.sh) verifies the SHA-256 of each download before installation. It places tools and charts under `.lab/`. Stop on a checksum mismatch and verify the upstream release.

| Component | Version | Role |
| --- | --- | --- |
| kind / Kubernetes | 0.33.0 / 1.35.8 | One control plane and two workers |
| kubectl / Helm | 1.35.8 / 3.19.2 | Cluster operations and chart installation |
| Metrics Server | 0.9.2 | CPU and memory samples |
| KEDA | 2.21.2 | PostgreSQL scaler and external metrics |
| VPA | Fairwinds chart 5.2.3, app 1.7.1 | Recommender only |
| PostgreSQL | 17 Alpine | Digest pinned in [values.yaml](../values.yaml) |
| k6 | 2.4.0 | Load generation and threshold checks |
| Karpenter | AWS provider 1.16.0 schemas | Optional pool validation only |

## 3. Run the preflight checks

```bash
bash check.sh
bash database-test.sh
```

The first command checks Go formatting, dependency integrity, static analysis, race tests, Helm rendering, scaling bounds and custom resource schemas. The database integration test is marked skipped in the first command unless a dedicated test DB is configured. The second command runs it against a fresh PostgreSQL container, then stops that container. Expect one accepted batch after eight concurrent submissions.

To inspect the rendered manifests, open `.lab/rendered.yaml`. The dedicated EKS variant is in `.lab/dedicated.yaml`. The generated pool in `.lab/pool.yaml` contains fake IDs for validation only.

## 4. Deploy a three-node cluster

```bash
python3 -u lab.py up
python3 lab.py k get nodes
python3 lab.py k -n parcel get pods,svc,pvc
python3 lab.py k -n parcel get hpa,scaledobject,vpa,pdb
```

The launcher builds a static Linux binary, copies it into a scratch image and loads that image into kind. It installs Metrics Server, the VPA recommender and KEDA. It creates a restricted namespace, generates database credentials and installs the local Helm chart.

`lab.py k` runs kubectl using the lab's private kubeconfig and named context. The scripts leave the user's default kubeconfig alone. Keep `.lab/config` and the entire generated directory private. One checkout manages one cluster.

After the controllers settle, expect two web Pods, two API Pods, a bound database claim and one database Pod. The worker Deployment may start with a single replica while KEDA initializes. It should settle at zero on an empty queue. The first CPU metric may be unavailable until Metrics Server collects a sample.

## 5. Run the verification cycle

```bash
python3 -u lab.py test
cat .lab/results.md
cat .lab/k6.json
column -s, -t .lab/timeline.csv
```

If `column` is missing, use `cat .lab/timeline.csv`. The test starts from idle, checks the eviction API, submits 300 orders and runs k6 for 105 seconds. It waits for both controllers to scale back down. Do not queue more work during this measurement. Read the [acceptance rules](testing.md) before interpreting a partial result.

In a second terminal, use the repository root and the virtual environment's interpreter to watch changes.

```bash
.venv/bin/python lab.py k -n parcel get deployments -w
```

Press Ctrl+C to stop watching. Test results are overwritten on each run. Save the three result files separately if you plan to compare runs.

## 6. Use the dispatch board

```bash
python3 lab.py k -n parcel port-forward --address=127.0.0.1 svc/parcel-web 8080:8080
```

Open [the local board](http://127.0.0.1:8080). Select **Queue 100 orders**. The page refreshes every two seconds. The waiting count should fall and completed orders should increase. **Workers seen** counts distinct processors that committed work over the lifetime of the database. The Deployment shows current replicas. Use the board only on a trusted local machine because the demo has no user authentication.

Press Ctrl+C to close the tunnel. Wait for the queue to empty before repeating the automated test.

## 7. Remove the lab

```bash
python3 lab.py down
.lab/bin/kind get clusters
deactivate
```

Cleanup targets the recorded cluster and the local Parcel image tag. The database lives inside kind and its contents disappear with the cluster. The local reports, tool downloads and shared Docker caches remain. For a partially completed setup, run `.venv/bin/python lab.py down` from the same checkout. If cleanup fails, retain the cluster state file and follow the [runbook](operations.md).
