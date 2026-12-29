# Operations and incident recovery

[Overview](../README.md) · [Ubuntu guide](quickstart.md) · [Architecture](architecture.md) · [Verification](testing.md) · [Capacity](capacity.md)

Keep the original evidence before changing the system. Start in the repository root. These commands use the context recorded by the disposable kind launcher.

```bash
source .venv/bin/activate
parcel_kubectl() { python3 lab.py k "$@"; }
parcel_kubectl get nodes -o wide
parcel_kubectl -n parcel get pods -o wide
parcel_kubectl -n parcel get deployments,statefulsets,pvc,hpa,vpa,pdb,scaledobject
parcel_kubectl -n parcel get events --sort-by=.metadata.creationTimestamp | tail -35
```

## Triage by symptom

| Observation | Inspect first | Decision |
| --- | --- | --- |
| Dashboard loads but counters stop | API readiness and endpoints | Separate a proxy problem from a database outage |
| HPA displays an unknown target | Resource metrics and CPU requests | Restore metrics before tuning thresholds |
| Queue is positive, workers stay at zero | ScaledObject conditions and credentials | Verify the scaler can read the depth view |
| Desired workers exceed ready workers | Pod events and node allocation | Check scheduling, image pulls and resource pressure |
| Ready workers, no completions | Consumer logs and database locks | Verify the worker login and transaction progress |
| PDB blocks a drain | Healthy count and disruption allowance | Decide whether redundancy exists |
| k6 fails after scaling | Failure rate, p95, CPU and tunnel logs | Distinguish saturation from loss of the local tunnel |
| VPA has no target | Recommender logs and samples | Wait for metrics and inspect target selection |

## 1. Cluster startup or image failure

```bash
parcel_kubectl get pods -A -o wide
parcel_kubectl -n parcel describe statefulset parcel-db
parcel_kubectl -n parcel describe pvc data-parcel-db-0
parcel_kubectl -n parcel logs parcel-db-0 --tail=50
parcel_kubectl -n parcel get endpointslices
```

The database needs a working default storage class. The application uses a locally loaded image with `imagePullPolicy: Never`. An `ErrImageNeverPull` event points to the image tag or kind import. A database image pull failure can instead reflect registry access or rate limits. Keep the pinned digest in place while investigating.

PostgreSQL runs the initialization SQL only for a new data directory. Editing the ConfigMap does not migrate an existing database. Do not delete a PVC to repair authentication. For the disposable lab, preserve the test evidence first, then recreate the lab if the data is expendable. Use reviewed migrations and a tested backup procedure for persistent deployments.

## 2. CPU HPA stays flat

```bash
parcel_kubectl get apiservice v1beta1.metrics.k8s.io
parcel_kubectl -n kube-system logs deployment/metrics-server --tail=40
parcel_kubectl -n parcel top pods --containers
parcel_kubectl -n parcel describe hpa parcel-api
parcel_kubectl -n parcel get deployment parcel-api -o yaml
```

Check that the load reaches `/api/tour` and that the pending workload is actually CPU-bound. The dashboard only polls statistics. Look for `ScalingActive`, `AbleToScale` and `ScalingLimited`. Compare usage against the 50m request and 55% target. A missing CPU request can prevent utilization calculations. Short traffic bursts can finish before a new sample arrives.

If desired replicas rise but Ready stays flat, inspect scheduling events and database readiness. Raising the HPA maximum cannot fix insufficient node capacity, an unavailable database or an invalid image.

## 3. Workers remain idle or the queue stops draining

```bash
parcel_kubectl get apiservice v1beta1.external.metrics.k8s.io
parcel_kubectl -n parcel describe scaledobject parcel-worker
parcel_kubectl -n parcel get triggerauthentication parcel-depth
parcel_kubectl -n parcel get hpa
parcel_kubectl -n keda logs deployment/keda-operator --tail=50
parcel_kubectl -n parcel exec parcel-db-0 -- psql -U postgres -d parcel -c 'SELECT depth FROM pending_count'
parcel_kubectl -n parcel get pods -l app=parcel-worker -o wide
```

When depth is positive, expect activation after a polling interval plus startup. KEDA uses `parcel_scaler` and the `scaler` key. The worker uses `parcel_worker` and the `worker` key. Successful activation proves the scaler read its signal. It cannot establish that a consumer can update a job.

For running workers, inspect their recent logs and committed progress.

```bash
parcel_kubectl -n parcel logs -l app=parcel-worker --tail=20 --prefix
parcel_kubectl -n parcel exec parcel-db-0 -- psql -U postgres -d parcel \
  -c 'SELECT processor, count(*) FROM jobs GROUP BY processor ORDER BY processor'
```

A null processor identifies unfinished items. During an active run, completion counts should rise. After the queue reaches zero, allow the cooldown to finish. Distinct processor names stay in completed rows even after the Pods have disappeared.

## 4. Database eviction is denied

```bash
parcel_kubectl -n parcel get pdb
parcel_kubectl -n parcel describe pdb parcel-db
parcel_kubectl -n parcel get pods -l app=parcel-db -o wide
```

A healthy singleton with `minAvailable: 1` has no permitted voluntary disruptions. This is the intended result. A PDB cannot move local storage or turn a singleton into a highly available database. For a planned maintenance event, verify recovery and storage placement, add real database redundancy or plan a controlled outage. Avoid bypassing the budget as a routine fix.

## 5. Latency or correctness regression

Inspect `.lab/k6.json`, `.lab/timeline.csv` and `.lab/forward.log` together. The automated test uses one web Pod through a local tunnel. A tunnel failure can interrupt the whole request stream. An HTTP 200 with an incorrect route distance still fails the k6 correctness check.

```bash
parcel_kubectl -n parcel logs -l app=parcel-web --tail=20 --prefix
parcel_kubectl -n parcel logs -l app=parcel-api --tail=20 --prefix
parcel_kubectl -n parcel get vpa parcel-api -o yaml
parcel_kubectl -n vpa logs deployment/vpa-recommender --tail=40
```

If the application is healthy, compare CPU limits, connection counts, measured worker drain time and host contention. Record initial conditions and change one variable per experiment. Keep passwords, raw Secrets and kubeconfig contents out of logs and issue reports.

## 6. Roll back an experimental chart change

Stop additional traffic. Determine which release revision was healthy and whether the database remains compatible. In a disposable lab with a previous release, supply a reviewed revision number.

```bash
parcel_helm() { .lab/bin/helm --kubeconfig "$PWD/.lab/config" -n parcel "$@"; }
parcel_helm history parcel
read -r -p 'Healthy revision number > ' REVISION
parcel_helm rollback parcel "$REVISION" --wait --timeout 5m
parcel_kubectl -n parcel get deployments,statefulsets,hpa,pdb,scaledobject
```

The initial installation has only revision 1. A Helm rollback does not reverse database writes. Verify the API, check pending orders and rerun the [acceptance cycle](testing.md) after the queue is empty.

## 7. Interrupted setup or cleanup

Check the Docker context, compare `.lab/cluster` with `.lab/bin/kind get clusters` and restore access to the original daemon. Run `python3 lab.py down` from that checkout. Preserve the state file until the matching cluster is removed. Avoid system-wide pruning or deleting unrelated clusters.
