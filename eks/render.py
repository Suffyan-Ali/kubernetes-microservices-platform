"""Render an opt-in Karpenter pool. No AWS or Kubernetes calls."""
import os
from pathlib import Path
import re
import yaml

patterns = {
    "NODE_ROLE": r"[A-Za-z0-9_+=,.@-]{1,64}",
    "AMI_ID": r"ami-[0-9a-f]{17}",
    "CLUSTER_NAME": r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}",
    "SECURITY_GROUP": r"sg-[0-9a-f]{17}",
}


def resolve(v):
    if isinstance(v, list):
        return [resolve(item) for item in v]
    if isinstance(v, dict):
        return {k: resolve(item) for k, item in v.items()}
    if v in patterns:
        s = os.getenv(v, "")
        if not re.fullmatch(patterns[v], s):
            raise SystemExit(f"Missing or invalid {v}")
        return s
    return v


if __name__ == "__main__":
    docs = yaml.safe_load_all(Path(__file__).with_name("pool.yaml").read_text())
    print(yaml.safe_dump_all([resolve(d) for d in docs], sort_keys=False))
