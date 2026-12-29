"""Check the rendered resources, including CRDs from the exact releases in tools.sh."""
from pathlib import Path
import subprocess
import unittest
import yaml
from jsonschema import Draft4Validator


def load(name):
    content = (Path(".lab") / (name + ".yaml")).read_text()
    return [v for v in yaml.load_all(content, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if v]


def index(name):
    return {(v["kind"], v["metadata"]["name"]): v["spec"] for v in load(name) if "spec" in v}


class Chart(unittest.TestCase):
    def setUp(self):
        self.objects = index("rendered")

    def test_scaling(self):
        hpa = self.objects["HorizontalPodAutoscaler", "parcel-api"]
        keda = self.objects["ScaledObject", "parcel-worker"]
        self.assertEqual((hpa["minReplicas"], hpa["maxReplicas"]), (2, 6))
        self.assertEqual(hpa["scaleTargetRef"]["name"], "parcel-api")
        self.assertEqual(keda["scaleTargetRef"]["name"], "parcel-worker")
        self.assertEqual((keda["minReplicaCount"], keda["maxReplicaCount"]), (0, 4))
        self.assertEqual(keda["triggers"][0]["metadata"]["query"], "SELECT depth FROM pending_count")
        for name in ("parcel-worker", "parcel-api"):
            self.assertNotIn("replicas", self.objects["Deployment", name])
        self.assertEqual(self.objects["VerticalPodAutoscaler", "parcel-api"]["updatePolicy"]["updateMode"], "Off")

    def test_traffic_and_disruption_selectors(self):
        for name in ("parcel-api", "parcel-web", "parcel-db"):
            spec = self.objects["StatefulSet" if name == "parcel-db" else "Deployment", name]
            labels = spec["template"]["metadata"]["labels"]
            self.assertEqual(self.objects["Service", name]["selector"], labels)
            pdb = self.objects["PodDisruptionBudget", name]
            self.assertEqual(pdb["selector"]["matchLabels"], labels)
            self.assertEqual(pdb["minAvailable"], 1)
        self.assertNotIn(("PodDisruptionBudget", "parcel-worker"), self.objects)

    def test_resources_and_credentials(self):
        for (kind, name), spec in self.objects.items():
            if kind not in ("Deployment", "StatefulSet"):
                continue
            pod = spec["template"]["spec"]
            self.assertFalse(pod["automountServiceAccountToken"])
            c, = pod["containers"]
            for field in ("requests", "limits"):
                self.assertEqual(set(c["resources"][field]), {"cpu", "memory"})
            self.assertFalse(c["securityContext"]["allowPrivilegeEscalation"])
            keys = [e["valueFrom"]["secretKeyRef"]["key"] for e in c["env"] if "valueFrom" in e]
            if name != "parcel-db":
                self.assertEqual(keys, [] if name == "parcel-web" else [c["name"]])
        self.assertFalse(any(o["kind"] == "Secret" for o in load("rendered")))

    def test_custom_resources(self):
        schemas = {}
        for name in ("kedarender", "vparender", "nc", "np"):
            for crd in load(name):
                if crd["kind"] != "CustomResourceDefinition":
                    continue
                spec = crd["spec"]
                for v in spec["versions"]:
                    if v["served"]:
                        schemas[spec["group"] + "/" + v["name"], spec["names"]["kind"]] = v["schema"]["openAPIV3Schema"]
        custom = [o for o in load("rendered") + load("pool")
                  if o["kind"] in {"ScaledObject", "TriggerAuthentication", "VerticalPodAutoscaler", "NodePool", "EC2NodeClass"}]
        self.assertEqual(len(custom), 5)
        for o in custom:
            Draft4Validator(schemas[o["apiVersion"], o["kind"]]).validate(o)

    def test_worker_placement(self):
        key = ("Deployment", "parcel-worker")
        self.assertNotIn("nodeSelector", self.objects[key]["template"]["spec"])
        worker = index("dedicated")[key]["template"]["spec"]
        pool = index("pool")["NodePool", "parcel-workers"]
        self.assertEqual(worker["nodeSelector"], pool["template"]["metadata"]["labels"])
        taint, = pool["template"]["spec"]["taints"]
        self.assertEqual(worker["tolerations"], [dict(taint, operator="Equal")])
        self.assertEqual(pool["limits"]["cpu"], "8")

    def test_invalid_bounds(self):
        for param in ("api.min=1", "api.max=1", "worker.jobsPerReplica=0"):
            p = subprocess.run(["helm", "template", "parcel", ".", "--set", param], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("Invalid scaling bounds", p.stderr)
