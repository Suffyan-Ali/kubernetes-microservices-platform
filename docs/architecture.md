# Architecture and design decisions

[Overview](../README.md) · [Ubuntu guide](quickstart.md) · [Verification](testing.md) · [Runbook](operations.md) · [Capacity planning](capacity.md)

Parcel has two independent sources of demand. Delivery route calculations consume CPU while orders accumulate in a durable queue. A quiet website can still leave a large backlog. A busy route planner can consume CPU even with an empty queue. Each Deployment scales from the signal that describes its own work.

![An HTTP request enters the web frontend, reaches the API and creates jobs for PostgreSQL-backed workers](architecture.svg)

## Workloads and boundaries

| Workload | Responsibility | Replicas | Failure signal |
| --- | --- | --- | --- |
| `parcel-web` | Serve the dispatch board and proxy requests with the `/api/` prefix | 2 | HTML loads but API requests fail |
| `parcel-api` | Compute routes, create batches and read completion counts | 2–6 | CPU saturation, failed database readiness or HTTP 503 |
| `parcel-worker` | Claim one order at a time and record completion | 0–4 | Backlog persists or processors stop committing |
| `parcel-db` | Store batches and jobs on a volume claim | 1 | Unbound claim, failed database probe or connection errors |

The three application roles share one [Go binary](../main.go) and [scratch image](../Dockerfile). The `ROLE` variable selects the behavior. Separate Deployments give each role its own scaling policy, limits, shutdown behavior and access to credentials. The web role receives only an upstream URL. The API and worker each receive a different database login. The database bootstrap creates these roles from a runtime Secret.

The browser or k6 opens a local tunnel to the web Service. The tunnel selects one web Pod for the session. The reverse proxy opens new upstream connections to `parcel-api:8080` so the Kubernetes Service can distribute connections across the ready endpoints. This deliberately trades connection efficiency for visibility into scale-out. The local test includes tunnel overhead and cannot establish public ingress capacity.

## How a batch survives a retry

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as PostgreSQL
    participant W as Worker
    C->>A: Submit batch of 300
    A->>D: Insert unique batch and generate rows
    D-->>A: 300 rows committed
    A-->>C: HTTP 201
    C->>A: Retry same ID and quantity
    A->>D: Check existing quantity on conflict
    A-->>C: HTTP 200, no extra rows
    loop While work remains
        W->>D: Lock one unfinished row
        W->>W: Simulate dispatch for 500 ms
        W->>D: Record processor and commit
    end
    C->>A: Read batch progress
    A->>D: Aggregate committed state
    D-->>A: Pending, done and distinct processors
    A-->>C: JSON status
```

The [schema](../init.sql) gives batches a unique identifier and jobs a composite primary key of batch and item. A single data-modifying common table expression inserts the batch and generates its items. A concurrent retry that loses the insert reads the winner's committed quantity in a new statement. The same quantity returns HTTP 200. A different quantity returns HTTP 409.

Workers select a row with `FOR UPDATE SKIP LOCKED`. A second worker can claim another row without waiting for the first. The transaction records a timestamp and processor together. A canceled context or lost session before commit releases the lock and leaves the row unfinished. The queue-depth view counts unfinished rows, including rows claimed by an uncommitted transaction.

This transaction is deliberately short and simulates the external action. A real carrier API can succeed just before the database commit fails. Use an idempotency key at the carrier boundary, a transactional outbox and a reconciliation process for ambiguous outcomes. Avoid holding database locks across slow external calls.

## How the controllers cooperate

![Metrics Server feeds the CPU HPA while KEDA uses a database view for worker demand. VPA advises on sizing and Karpenter is optional](scaling.svg)

### HTTP demand

1. [k6](../load.js) calls the deterministic route endpoint. The API evaluates different starting points over 180 synthetic stops.
2. Metrics Server collects Pod resource usage from kubelets. The Kubernetes HPA controller reads current CPU and compares it with a 55% utilization target.
3. Each API Pod requests 50 millicores. The target is therefore 27.5 millicores per Pod. With two ready Pods at 110% utilization, the basic estimate is `ceil(2 × 110 / 55) = 4` replicas.
4. The HPA respects its two-to-six range. Missing samples, readiness, tolerance and rate limits can change the actual decision. A 30-second downscale window reduces rapid reversals.

### Queue demand

1. The KEDA operator checks PostgreSQL every five seconds while the worker pool is idle. Its login can select only the queue depth view among the application's relations.
2. A positive value activates workers. For active scaling KEDA provides external metrics to the HPA that it manages. A target of 30 orders per worker gives a nominal demand of ten for 300 waiting orders, capped at four.
3. The generated HPA uses a 20-second scale-down stabilization window. KEDA's 30-second cooldown governs the return to zero. Polling and controller scheduling introduce additional delay.
4. The [Helm templates](../templates/services.yaml) omit `spec.replicas` for both autoscaled Deployments. Reapplying the chart therefore avoids repeatedly overwriting their replica counts.

### Recommendations and capacity

The [VPA](../templates/scaling.yaml) targets the API with `updateMode: Off`. Only the recommender is installed. An automatic change to the CPU request would also change the denominator of the CPU-based HPA. Review these recommendations over a representative period, then change requests through an explicit values revision and rerun the traffic test.

The default kind cluster has fixed capacity. The optional [Karpenter template](../eks/pool.yaml) defines a tainted EKS pool for workers. The scheduler first needs an eligible pending Pod. A long queue alone cannot trigger node creation. See [capacity planning](capacity.md) for the prerequisites and the boundary of the test.

## API contract

| Request | Response | Important detail |
| --- | --- | --- |
| `GET /` | Web dashboard | Polls aggregate metrics every two seconds |
| `GET /ready` | 200 when ready | API pings the database. Web checks its own HTTP process. |
| `GET /api/tour` | `{"distance":16156}` | Synthetic distance units, computed on each request |
| `POST /api/batches` | 201, 200, 400 or 409 | JSON body up to 1 KiB. Use `{"id":"demo-1","quantity":100}`. |
| `GET /api/stats?id=demo-1` | `total`, `pending`, `done` and `workers` | An unknown ID produces zero counts. Omit the query for all batches. |

IDs accept 1–48 ASCII letters, digits, underscores or hyphens. Quantities range from 1 to 300. A transient database failure can return 503. Use the same ID and quantity to retry an ambiguous submission.

## Failure boundaries and hardening

- Pod Security Admission enforces the restricted profile in the application namespace. The application drops capabilities, runs as a numeric non-root user and uses a read-only root filesystem. The database needs writable storage. Workloads disable automatic API token mounts.
- PDBs require one available Pod for the web, API and database. Two healthy API replicas normally allow one voluntary eviction. The single database replica permits zero. The budget protects a planned eviction through the eviction API, while a host failure can still remove the only database instance.
- The controller install uses a kubelet certificate verification exception specific to kind. Production requires trusted kubelet serving certificates, database TLS, network segmentation, separate secret management, authenticated ingress, backup and restore tests and a resilient database.
- The default database, queue and node storage share one Docker host. The workload has no real customer records or external dispatch integration.

## Primary references

- Kubernetes [horizontal autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/), [vertical autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/) and [disruption budgets](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)
- [KEDA PostgreSQL scaler](https://keda.sh/docs/2.21/scalers/postgresql/), [ScaledObject settings](https://keda.sh/docs/2.21/reference/scaledobject-spec/) and [Metrics Server](https://github.com/kubernetes-sigs/metrics-server)
- PostgreSQL [locking clauses](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE) and [INSERT conflict handling](https://www.postgresql.org/docs/current/sql-insert.html)
