"""
OpenAlbedo Empirical ML & Physics Validation Benchmark.

Evaluates trained rooftop material classifiers (`mobilenet_v3_small` / `resnet18`)
against `data/cnn_dataset/` (cross-city generalization, per-class F1, and ECE),
and verifies CRIMS thermodynamic invariants.

Usage:
    python scripts/evaluate_benchmarks.py
"""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import torch
from PIL import Image

from openalbedo.core.crims import (
    calc_stull_wet_bulb,
    simulate_24h_transient_indoor_microclimate,
    simulate_building_thermodynamics,
)
from openalbedo.models.cnn import ID_TO_MATERIAL, create_material_classifier
from openalbedo.models.patch_extractor import normalize_patch_tensor


def _compute_ece(confidences: np.ndarray, correct: np.ndarray, n_bins: int = 10) -> float:
    """Expected Calibration Error across equal-width probability bins."""
    if confidences.size == 0:
        return 0.0
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = float(confidences.size)
    for idx in range(n_bins):
        lo, hi = bins[idx], bins[idx + 1]
        mask = (confidences > lo) & (confidences <= hi) if idx > 0 else (confidences >= lo) & (confidences <= hi)
        if not np.any(mask):
            continue
        acc = float(np.mean(correct[mask]))
        conf = float(np.mean(confidences[mask]))
        ece += (float(np.sum(mask)) / n) * abs(acc - conf)
    return ece


def evaluate_cnn_dataset(
    dataset_dir: Path,
    backbone: str = "mobilenet_v3_small",
    batch_size: int = 64,
) -> Dict[str, object]:
    """Run batch evaluation on labeled `class_<id>` folders."""
    samples: List[Tuple[Path, int, str]] = []
    for class_dir in sorted(dataset_dir.glob("class_*")):
        if not class_dir.is_dir():
            continue
        try:
            label = int(class_dir.name.split("_")[-1])
        except ValueError:
            continue
        for img_path in sorted(class_dir.glob("*.png")):
            city = img_path.name.split("_")[0] if "_" in img_path.name else "Unknown"
            samples.append((img_path, label, city))

    if not samples:
        return {"error": f"No samples found under {dataset_dir}"}

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = create_material_classifier(backbone=backbone, pretrained=False, load_default_weights=True)
    model.to(device)
    model.eval()

    preds: List[int] = []
    confs: List[float] = []
    labels: List[int] = []
    cities: List[str] = []

    for start in range(0, len(samples), batch_size):
        chunk = samples[start : start + batch_size]
        tensors = []
        for path, label, city in chunk:
            with Image.open(path) as img:
                rgb = np.asarray(img.convert("RGB").resize((256, 256), Image.Resampling.BILINEAR))
            tensors.append(normalize_patch_tensor(rgb))
            labels.append(label)
            cities.append(city)

        batch_tensor = torch.from_numpy(np.stack(tensors, axis=0)).to(device)
        with torch.no_grad():
            logits = model(batch_tensor)
            probs = torch.softmax(logits, dim=-1).cpu().numpy()

        for row in probs:
            pred = int(np.argmax(row))
            preds.append(pred)
            confs.append(float(row[pred]))

    y_true = np.array(labels, dtype=np.int64)
    y_pred = np.array(preds, dtype=np.int64)
    conf_arr = np.array(confs, dtype=np.float64)
    correct_arr = (y_true == y_pred).astype(np.float64)

    per_class = {}
    for cls_id in sorted(set(labels)):
        tp = int(np.sum((y_true == cls_id) & (y_pred == cls_id)))
        fp = int(np.sum((y_true != cls_id) & (y_pred == cls_id)))
        fn = int(np.sum((y_true == cls_id) & (y_pred != cls_id)))
        prec = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        name = ID_TO_MATERIAL[cls_id].value if cls_id in ID_TO_MATERIAL else f"class_{cls_id}"
        per_class[name] = {
            "support": int(np.sum(y_true == cls_id)),
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    city_stats = defaultdict(lambda: [0, 0])
    for city, is_ok in zip(cities, correct_arr):
        city_stats[city][0] += 1
        city_stats[city][1] += int(is_ok)

    city_accuracy = {
        city: {
            "samples": total,
            "accuracy": round(ok / max(1, total), 4),
        }
        for city, (total, ok) in sorted(city_stats.items())
    }

    return {
        "backbone": backbone,
        "has_trained_weights": bool(getattr(model, "has_trained_weights", False)),
        "total_samples": len(samples),
        "overall_accuracy": round(float(np.mean(correct_arr)), 4),
        "ece_10_bins": round(_compute_ece(conf_arr, correct_arr, n_bins=10), 4),
        "per_class": per_class,
        "by_city": city_accuracy,
    }


def evaluate_physics_invariants() -> Dict[str, object]:
    """Verify key CRIMS thermodynamic bounds across albedo and climate sweeps."""
    dark = simulate_building_thermodynamics(albedo=0.15, u_mat=50.0, t_amb=42.0, rh_amb=55.0, i_solar=950.0, cos_theta_z=0.95)
    cool = simulate_building_thermodynamics(albedo=0.80, u_mat=50.0, t_amb=42.0, rh_amb=55.0, i_solar=950.0, cos_theta_z=0.95)
    transient_dark = simulate_24h_transient_indoor_microclimate(albedo=0.15, u_mat=3.2)
    transient_cool = simulate_24h_transient_indoor_microclimate(albedo=0.80, u_mat=3.2)

    twb_bound_ok = all(
        calc_stull_wet_bulb(t, rh) <= t + 1e-9
        for t in (-10.0, 15.0, 35.0, 48.0)
        for rh in (5.0, 50.0, 99.0)
    )
    return {
        "steady_wet_bulb_relief_c": round(dark.t_wb_in - cool.t_wb_in, 2),
        "transient_peak_wet_bulb_relief_c": round(transient_dark.t_wb_in_peak_day - transient_cool.t_wb_in_peak_day, 2),
        "nocturnal_11pm_relief_c": round(transient_dark.t_wb_in_nocturnal_11pm - transient_cool.t_wb_in_nocturnal_11pm, 2),
        "stull_twb_le_tdb_invariant": twb_bound_ok,
        "monotonic_cooling_invariant": (cool.t_wb_in < dark.t_wb_in) and (transient_cool.t_wb_in_peak_day < transient_dark.t_wb_in_peak_day),
    }


def main() -> None:
    dataset_dir = Path("data/cnn_dataset")
    print("=== OpenAlbedo Empirical ML & Physics Validation ===")
    if dataset_dir.exists():
        ml_report = evaluate_cnn_dataset(dataset_dir, backbone="mobilenet_v3_small")
        print(f"Backbone: {ml_report.get('backbone')} (trained_weights={ml_report.get('has_trained_weights')})")
        print(f"Samples: {ml_report.get('total_samples')} | Accuracy: {ml_report.get('overall_accuracy')} | ECE: {ml_report.get('ece_10_bins')}")
        print("Per-class metrics:")
        for cls_name, stats in ml_report.get("per_class", {}).items():
            print(f"  - {cls_name}: n={stats['support']}, P={stats['precision']}, R={stats['recall']}, F1={stats['f1']}")
        print("Cross-city accuracy:")
        for city, stats in ml_report.get("by_city", {}).items():
            print(f"  - {city}: n={stats['samples']}, acc={stats['accuracy']}")
    else:
        print(f"Dataset directory {dataset_dir} not found; skipping CNN evaluation.")

    phys = evaluate_physics_invariants()
    print("\nPhysics Invariants:")
    for k, v in phys.items():
        print(f"  - {k}: {v}")


if __name__ == "__main__":
    main()
