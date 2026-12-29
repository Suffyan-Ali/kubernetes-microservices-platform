# Verification and interpretation

[Overview](../README.md) · [Architecture](architecture.md) · [Ubuntu walkthrough](quickstart.md) · [Incident runbook](operations.md) · [Capacity](capacity.md)

The [read-only CI workflow](../.github/workflows/verify.yml) runs for pushes to main, pull requests and manual dispatches. It creates an isolated cluster and attempts cleanup on both success and failure. An overlapping run on the same branch supersedes an older run. Review the [first complete run](https://github.com/Suffyan-Ali/kubernetes-microservices-platform/actions/runs/52454520005) or choose the latest completed run from [Actions](https://github.com/Suffyan-Ali/kubernetes-microservices-platform/actions/workflows/verify.yml).

## What passes and what fails

| Test | Evidence required |
| --- | --- |
| [Go tests](../main_test.go) | Valid bounded input, deterministic route length, proxy routing and structured rejections |
| [Database race test](../database-test.sh) | Eight simultaneous submissions of one ID create exactly one batch. A conflicting quantity fails. The scaler can read depth but cannot read job rows. Multiple consumers finish 30 items. |
| [Chart checks](../test_chart.py) | Separate targets, matching PDB and Service selectors, resource requests, scoped credentials, valid custom resource schemas, worker placement and rejected invalid limits |
| Baseline | Two desired and Ready API replicas, zero desired and Ready workers |
| Voluntary disruption | Server-side dry run of one API eviction succeeds. A singleton database eviction is denied specifically by the disruption budget. No Pod is actually removed. |
| Submission | New batch returns 201, exact replay returns 200, conflicting replay returns 409. Exactly 300 rows exist. |
| Load | More than two Ready API replicas, multiple Ready workers and multiple distinct processors that committed work |
| Recovery | All 300 orders complete, the API returns to two replicas and workers return to zero within the test window |
| Advisory sizing | VPA in Off mode supplies both CPU and memory targets |

## Load model

The [k6 script](../load.js) runs ten virtual users for 105 seconds, each with a 20 ms pause between requests. Each response must carry the expected route length of 16156. The acceptance thresholds require more than 100 requests, fewer than 1% failed HTTP requests, over 99% successful correctness checks and p95 duration below 1,500 ms. A failed k6 process fails the verification job.

This closed-loop test slows down when the service gets slower. The local port forward selects one frontend Pod. The result includes local tunnel overhead. It cannot predict internet throughput or establish an end-user latency objective. A saturated service may still return correct results at a lower request rate.

The [live verifier](../exercise.py) reads Kubernetes desired and Ready replica counts approximately every five seconds. It checks that pending plus done remains 300 at each sample. The reported completion time is the first sample at which all items have committed. The clock starts after the submission and replay checks. Very short peaks can fall between samples.

## Evidence files

| Local output | Interpretation |
| --- | --- |
| `.lab/results.md` | Human-readable control results. A failed job can leave a partial report. |
| `.lab/k6.json` | Request count and rate, p95 in milliseconds, HTTP failure fraction and correctness fraction |
| `.lab/timeline.csv` | Elapsed time, requested and Ready counts for both Deployments, pending work and completions |
| `.lab/forward.log` | Tunnel diagnostics |

The job summary publishes the result table. The step log records the timeline. Raw files stay on the local host or ephemeral runner. Use the [capacity calculation](capacity.md#use-the-observed-timeline) to estimate average requested resources for a local run.

## Optional stress test

Use an isolated lab after the acceptance cycle. Start the [local tunnel](quickstart.md#6-use-the-dispatch-board) in another terminal. Copy the baseline result before changing the number of users.

```bash
cp .lab/k6.json .lab/baseline.json
ORIGIN=http://127.0.0.1:8080 CLIENTS=20 DURATION=120s .lab/bin/k6 run --no-usage-report load.js
cat .lab/baseline.json .lab/k6.json
```

Record changes in throughput, tail latency, error rate, CPU and readiness. Stop when the lab becomes unstable. This extra test exercises the HTTP path alone. To change queue demand, use the board independently. See [k6 thresholds](https://grafana.com/docs/k6/latest/using-k6/thresholds/) for the pass criteria mechanism.
