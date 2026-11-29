"""
OpenAlbedo 5-Class Rooftop Material CNN Training & Ablation Benchmark.

Fine-tunes MobileNetV3-Small (throughput backbone) and ResNet-18 (residual reference)
on real 30 cm ESRI World Imagery patches harvested from Overture Maps using spatially
disjoint train/validation splits (zero neighborhood leakage).

Outputs:
- openalbedo/models/weights/mobilenet_v3_small_rooftop.pth
- openalbedo/models/weights/resnet18_rooftop.pth
- data/cnn_training_report.json (accuracy, macro-F1, confusion matrix, CPU latency)
"""

import csv
import json
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from torch.utils.data import Dataset, DataLoader

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from openalbedo.models.cnn import (
    ID_TO_MATERIAL,
    create_material_classifier,
)
from openalbedo.models.patch_extractor import normalize_patch_tensor


MANIFEST_PATH = Path("data/cnn_dataset/manifest.csv")
WEIGHTS_DIR = Path("openalbedo/models/weights")
REPORT_PATH = Path("data/cnn_training_report.json")


def set_seed(seed: int = 42) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


class RooftopPatchDataset(Dataset):
    """Loads 256x256 30 cm RGB patches with overhead-invariant augmentations."""
    def __init__(self, rows: List[Dict], augment: bool = False):
        self.rows = rows
        self.augment = augment

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, int]:
        row = self.rows[idx]
        img = Image.open(row["image_path"]).convert("RGB")
        if img.size != (256, 256):
            img = img.resize((256, 256), Image.Resampling.BILINEAR)

        if self.augment:
            if random.random() < 0.5:
                img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if random.random() < 0.5:
                img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            k_rot = random.randint(0, 3)
            if k_rot == 1:
                img = img.transpose(Image.Transpose.ROTATE_90)
            elif k_rot == 2:
                img = img.transpose(Image.Transpose.ROTATE_180)
            elif k_rot == 3:
                img = img.transpose(Image.Transpose.ROTATE_270)

        arr = np.array(img, dtype=np.uint8)
        if self.augment:
            # Mild radiometric brightness/contrast jitter (+/- 10%)
            alpha = random.uniform(0.90, 1.10)
            beta = random.uniform(-10.0, 10.0)
            arr = np.clip(arr.astype(np.float32) * alpha + beta, 0.0, 255.0).astype(np.uint8)

        tensor = torch.from_numpy(normalize_patch_tensor(arr))
        return tensor, int(row["class_id"])


def compute_metrics(y_true: List[int], y_pred: List[int], num_classes: int = 5) -> Dict:
    cm = np.zeros((num_classes, num_classes), dtype=int)
    for t, p in zip(y_true, y_pred):
        cm[t, p] += 1

    accuracy = float(np.trace(cm) / max(1, np.sum(cm)))
    per_class = {}
    f1s = []
    for c in range(num_classes):
        tp = int(cm[c, c])
        fp = int(np.sum(cm[:, c]) - tp)
        fn = int(np.sum(cm[c, :]) - tp)
        prec = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)
        f1 = (2.0 * prec * rec) / max(1e-8, prec + rec) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
        per_class[ID_TO_MATERIAL[c].value] = {
            "support": int(np.sum(cm[c, :])),
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    return {
        "accuracy": round(accuracy, 4),
        "macro_f1": round(float(np.mean(f1s)), 4),
        "confusion_matrix": cm.tolist(),
        "per_class": per_class,
    }


def benchmark_latency_ms(model: nn.Module, n_runs: int = 30) -> float:
    model.eval()
    x = torch.randn(1, 3, 256, 256)
    with torch.no_grad():
        for _ in range(5):
            _ = model(x)
        t0 = time.perf_counter()
        for _ in range(n_runs):
            _ = model(x)
        elapsed = (time.perf_counter() - t0) / n_runs
    return round(elapsed * 1000.0, 2)


def train_backbone(
    backbone_name: str,
    train_rows: List[Dict],
    val_rows: List[Dict],
    epochs: int = 12,
    batch_size: int = 32,
    lr: float = 3e-4,
) -> Dict:
    print(f"\n[*] Training backbone: {backbone_name} (train={len(train_rows)}, val={len(val_rows)})")
    set_seed(42)

    train_ds = RooftopPatchDataset(train_rows, augment=True)
    val_ds = RooftopPatchDataset(val_rows, augment=False)
    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True, num_workers=0)
    val_loader = DataLoader(val_ds, batch_size=batch_size, shuffle=False, num_workers=0)

    # Inverse-frequency class weights for balanced learning across all 5 classes
    counts = Counter(int(r["class_id"]) for r in train_rows)
    total = len(train_rows)
    weights_list = [total / (5.0 * max(1, counts.get(c, 1))) for c in range(5)]
    class_weights = torch.tensor(weights_list, dtype=torch.float32)

    model = create_material_classifier(backbone=backbone_name, pretrained=True, num_classes=5)
    criterion = nn.CrossEntropyLoss(weight=class_weights, label_smoothing=0.05)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

    best_score = -1.0
    best_metrics = {}
    best_state = None
    history = []

    t_start = time.time()
    for epoch in range(1, epochs + 1):
        model.train()
        train_loss = 0.0
        for xb, yb in train_loader:
            optimizer.zero_grad()
            logits = model(xb)
            loss = criterion(logits, yb)
            loss.backward()
            optimizer.step()
            train_loss += float(loss.item()) * xb.size(0)
        scheduler.step()
        avg_loss = train_loss / max(1, len(train_rows))

        model.eval()
        y_true, y_pred = [], []
        with torch.no_grad():
            for xb, yb in val_loader:
                preds = torch.argmax(model(xb), dim=-1)
                y_true.extend(yb.tolist())
                y_pred.extend(preds.tolist())

        metrics = compute_metrics(y_true, y_pred, num_classes=5)
        score = 0.5 * metrics["accuracy"] + 0.5 * metrics["macro_f1"]
        history.append({
            "epoch": epoch,
            "train_loss": round(avg_loss, 4),
            "val_accuracy": metrics["accuracy"],
            "val_macro_f1": metrics["macro_f1"],
        })
        print(
            f"    Epoch {epoch:02d}/{epochs:02d} | Loss: {avg_loss:.4f} | "
            f"Val Acc: {metrics['accuracy']*100:.1f}% | Val Macro-F1: {metrics['macro_f1']:.3f}"
        )

        if score >= best_score:
            best_score = score
            best_metrics = metrics
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}

    train_secs = round(time.time() - t_start, 2)
    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    ckpt_name = "mobilenet_v3_small_rooftop.pth" if "mobilenet" in backbone_name else "resnet18_rooftop.pth"
    ckpt_path = WEIGHTS_DIR / ckpt_name

    if best_state is not None:
        model.load_state_dict(best_state)
    torch.save({
        "backbone": backbone_name,
        "num_classes": 5,
        "state_dict": model.state_dict(),
        "val_metrics": best_metrics,
        "class_mapping": {c: ID_TO_MATERIAL[c].value for c in range(5)},
    }, ckpt_path)

    latency_ms = benchmark_latency_ms(model)
    param_count = sum(p.numel() for p in model.parameters())

    print(
        f"[+] Saved best {backbone_name} checkpoint -> {ckpt_path} "
        f"(Acc: {best_metrics['accuracy']*100:.1f}%, Macro-F1: {best_metrics['macro_f1']:.3f}, "
        f"CPU Latency: {latency_ms} ms)"
    )

    return {
        "backbone": backbone_name,
        "checkpoint_path": str(ckpt_path).replace("\\", "/"),
        "parameters": param_count,
        "checkpoint_size_mb": round(ckpt_path.stat().st_size / (1024 * 1024), 2),
        "training_seconds": train_secs,
        "cpu_latency_ms_per_building": latency_ms,
        "best_validation": best_metrics,
        "history": history,
    }


def main():
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Dataset manifest not found at {MANIFEST_PATH}. Run harvest_rooftop_dataset.py first.")

    rows = []
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if Path(r["image_path"]).exists():
                rows.append(r)

    train_rows = [r for r in rows if r["split"] == "train"]
    val_rows = [r for r in rows if r["split"] == "val"]

    print("=" * 72)
    print(" OPENALBEDO: TRAINING & BENCHMARKING 5-CLASS SUBSTRATE CNNs")
    print(f" Total Patches: {len(rows)} | Spatial Train: {len(train_rows)} | Spatial Val: {len(val_rows)}")
    print("=" * 72)

    mb_res = train_backbone("mobilenet_v3_small", train_rows, val_rows, epochs=12, batch_size=32, lr=4e-4)
    rn_res = train_backbone("resnet18", train_rows, val_rows, epochs=12, batch_size=32, lr=3e-4)

    summary = {
        "dataset": {
            "total_patches": len(rows),
            "train_patches": len(train_rows),
            "val_patches": len(val_rows),
            "class_counts": {ID_TO_MATERIAL[c].value: sum(1 for r in rows if int(r["class_id"]) == c) for c in range(5)},
        },
        "models": {
            "mobilenet_v3_small": mb_res,
            "resnet18": rn_res,
        },
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("=" * 72)
    print(f"[+] Benchmark report saved to: {REPORT_PATH}")
    print("=" * 72)


if __name__ == "__main__":
    main()
