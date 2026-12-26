"""Evidence regression gates for the pinned, versioned synthetic suite."""
import json
from pathlib import Path


def check(report):
    baseline = json.loads(Path(__file__).with_name("baseline.json").read_text())
    errors = []
    for key in ("revision", "dataset_sha256", "questions", "documents", "chunks"):
        if report[key] != baseline[key]:
            errors.append(f"Review changed {key} before updating the baseline")
    single = report["single"]
    for group, target in baseline["single"]["groups"].items():
        current = single["groups"][group]
        if current["n"] != target["n"]:
            errors.append(f"{group} denominator changed")
        for metric in ("recall", "mrr", "ndcg", "complete"):
            if current[metric] + 0.005 < target[metric]:
                errors.append(f"{group} {metric} dropped to {current[metric]}")
    gate = single["thresholds"]["0.4"]
    for field, previous in baseline["single"]["thresholds"]["0.4"].items():
        if gate[field] > previous:
            errors.append(f"Threshold regression: {field}")
    missed = {row["id"] for row in single["cases"] if row.get("complete") == 0}
    for key in sorted(missed - set(baseline["single"]["missed"])):
        errors.append(f"New incomplete evidence: {key}")
    if errors:
        raise ValueError("; ".join(errors))
    print("Retrieval regression checks passed")
