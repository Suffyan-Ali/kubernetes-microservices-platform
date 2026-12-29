# Capacity, cost and optional EKS nodes

[Overview](../README.md) · [Architecture](architecture.md) · [Ubuntu guide](quickstart.md) · [Verification](testing.md) · [Runbook](operations.md)

## Start with requested resources

The Kubernetes scheduler uses requests for placement. Limits constrain container use. The following calculation uses the chart's [default values](../values.yaml) and includes only application containers. It excludes the control plane, autoscalers, system Pods, node overhead, surge replicas, storage and spare capacity.

| Component | Request per Pod | Limit per Pod | Idle count | Configured maximum |
| --- | --- | --- | ---: | ---: |
| Web | 50m CPU, 32 MiB | 500m CPU, 128 MiB | 2 | 2 |
| API | 50m CPU, 32 MiB | 400m CPU, 128 MiB | 2 | 6 |
| Worker | 50m CPU, 32 MiB | 250m CPU, 96 MiB | 0 | 4 |
| PostgreSQL | 100m CPU, 128 MiB | 500m CPU, 384 MiB | 1 | 1 |
| **Aggregate requests** | | | **300m, 256 MiB** | **700m, 512 MiB** |

At idle, the application releases 400 millicores and 256 MiB of requested capacity compared with keeping every Deployment at the configured maximum. A fixed VM may still cost the same. To estimate a bill, measure billable node hours, attached storage, network transfer and managed services in the chosen region. These lab results provide no cloud savings figure.

### Use the observed timeline

After `python3 lab.py test` the following calculation weights the previous desired replica count by each sampling interval. The estimate covers only the sampled period. The first and last timestamps bound the window.

```bash
python3 - <<'PY'
import csv
with open(".lab/timeline.csv") as f:
    rows = list(csv.DictReader(f))
seconds = 0
cpu = 0
memory = 0
for earlier, later in zip(rows, rows[1:]):
    dt = float(later["elapsed_s"]) - float(earlier["elapsed_s"])
    variable = int(earlier["api_desired"]) + int(earlier["worker_desired"])
    seconds += dt
    cpu += dt * (200 + 50 * variable)
    memory += dt * (192 + 32 * variable)
if seconds <= 0:
    raise SystemExit("Need at least two timestamped samples")
print(f"Mean desired requests over {seconds:.1f}s = {cpu/seconds:.1f}m CPU, {memory/seconds:.1f} MiB")
PY
```

The formula estimates desired requests. Pending Pods may have no node allocation. Terminating Pods may still consume resources. Cross-check with actual Pod status and historical resource metrics before changing capacity.

## Tune one variable at a time

1. Baseline latency, error rate, queue drain time and ready replica counts over several comparable runs. Include an idle period.
2. Examine the VPA target, bounds and recommendation age. The short demo primarily proves that advice is generated. Validate requests against normal and peak traffic over a longer interval before applying them.
3. Check throttling, garbage collection, database contention and memory pressure. More replicas can amplify a database bottleneck. Here each API process allows up to six open database connections. Include worker connections, KEDA, maintenance and rolling updates when sizing the database.
4. Recalculate the HPA trigger after changing CPU requests. Raising the API request from 50m to 100m doubles the CPU level represented by 55% utilization. Retest before accepting that change.
5. Compare queue age with the activation delay. If a first job cannot wait for a cold start, consider keeping one worker ready. Changing the minimum requires updating the scale-to-zero acceptance test as well.

## Optional Karpenter deployment path

The default workflow **does not create AWS resources**. It renders a NodePool and EC2NodeClass with inert test IDs and validates them against the AWS provider's versioned CRD schemas. Schema validation cannot exercise EC2 placement, IAM, node bootstrap, Kubernetes admission expressions or consolidation. The following path is for an independently prepared EKS sandbox and can incur charges.

### 1. Establish the prerequisites

- Use a dedicated EKS sandbox with Karpenter and matching v1 CRDs already installed. Place Karpenter, DNS, web, API, database and metrics components on independent baseline nodes.
- Supply a node IAM role authorized for the cluster, the controller permissions for instance profiles and role passing, a matching security group and a pinned EKS-compatible x86-64 AL2023 AMI in the target region.
- Tag eligible private subnets with both `karpenter.sh/discovery=<cluster-name>` and `parcel.dev/network=private`. Verify outbound registry access, cluster endpoints, available Pod addresses and instance quotas.
- Use a cluster-accessible application image pinned by digest with `pullPolicy: IfNotPresent`. Review workload identity, database security, TLS, storage, image pull permissions and backups before preparing a cloud deployment. Do not copy the kind kubeconfig or generated credentials into EKS.

### 2. Render and review the pool

The [renderer](../eks/render.py) reads four environment variables and writes YAML to stdout. Fill the prompts from the target environment. The renderer never applies resources.

```bash
source .venv/bin/activate
mkdir -p .lab
read -r -p 'Sandbox kubeconfig context > ' EKS_CONTEXT
read -r -p 'EKS cluster name > ' CLUSTER_NAME
read -r -p 'Node IAM role name > ' NODE_ROLE
read -r -p 'Pinned AL2023 AMI ID > ' AMI_ID
read -r -p 'Node security group ID > ' SECURITY_GROUP
export CLUSTER_NAME NODE_ROLE AMI_ID SECURITY_GROUP
python3 eks/render.py > .lab/eks-reviewed.yaml
cat .lab/eks-reviewed.yaml
kubectl --context "$EKS_CONTEXT" get nodes
kubectl --context "$EKS_CONTEXT" apply --dry-run=server -f .lab/eks-reviewed.yaml
```

The [pool](../eks/pool.yaml) selects on-demand C or M instances with two or four vCPUs, generation six or later. It uses a matching label and NoSchedule taint. The pool limits are eight vCPUs and 32 GiB of memory. These are provisioning constraints with eventual reconciliation. Use independent cloud budgets and alerts. The pool requests consolidation after two empty minutes and expires nodes after seven days.

### 3. Observe the optional node lifecycle

For a reviewed sandbox deployment only, apply the rendered resources. The commands below assume an existing `parcel` Helm release in the `parcel` namespace with a registry image and cloud prerequisites already configured. Check the current revision and image first.

```bash
helm --kube-context "$EKS_CONTEXT" -n parcel history parcel
kubectl --context "$EKS_CONTEXT" -n parcel get deployment parcel-worker -o jsonpath='{.spec.template.spec.containers[0].image}'
kubectl --context "$EKS_CONTEXT" apply -f .lab/eks-reviewed.yaml
kubectl --context "$EKS_CONTEXT" get ec2nodeclass parcel-workers
kubectl --context "$EKS_CONTEXT" get nodepool parcel-workers
helm --kube-context "$EKS_CONTEXT" upgrade parcel . -n parcel --reuse-values --set worker.dedicatedPool=true
```

Submit a synthetic batch through a local port forward to the sandbox web Service. KEDA requests a worker. A matching Pod can remain Pending while Karpenter creates a NodeClaim. Observe the claim, node readiness, worker placement, queue completion and eventual consolidation.

```bash
kubectl --context "$EKS_CONTEXT" get nodeclaims -l karpenter.sh/nodepool=parcel-workers
kubectl --context "$EKS_CONTEXT" get nodes -l parcel.dev/pool=workers
kubectl --context "$EKS_CONTEXT" -n parcel get pods -l app=parcel-worker -o wide
kubectl --context "$EKS_CONTEXT" -n parcel describe scaledobject parcel-worker
```

A worker becoming Ready requires scheduling, image availability and a healthy node. The database's committed completion count is the stronger proof that a worker can process orders.

### 4. Retire dedicated capacity

Stop submissions and confirm zero pending jobs. Return worker placement to the prior reviewed release values. Confirm no dependent workloads still require the pool. Wait for empty nodes and their NodeClaims to disappear before retiring the resources owned by this demo.

```bash
helm --kube-context "$EKS_CONTEXT" upgrade parcel . -n parcel --reuse-values --set worker.dedicatedPool=false
kubectl --context "$EKS_CONTEXT" get nodeclaims -l karpenter.sh/nodepool=parcel-workers
kubectl --context "$EKS_CONTEXT" get nodes -l parcel.dev/pool=workers
```

After both listings are empty, remove the demo NodePool first and then its EC2NodeClass through the same infrastructure change process. Verify in AWS that the tagged instances and associated resources have been released. Existing baseline resources continue to incur their normal charges.

References include [Karpenter NodePools](https://karpenter.sh/docs/concepts/nodepools/), [AWS NodeClasses](https://karpenter.sh/docs/concepts/nodeclasses/) and [disruption controls](https://karpenter.sh/docs/concepts/disruption/).
