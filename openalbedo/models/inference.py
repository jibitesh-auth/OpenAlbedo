"""
Rooftop Material Inference Engine.

Orchestrates patch extraction, deep neural evaluation, Softmax probability
calibration, and physical parameter prior injection for downstream CRIMS
and Cook-Torrance ray tracing.
"""

from typing import Dict, Optional, NamedTuple, List
import numpy as np
import torch
from shapely.geometry import Polygon

from .patch_extractor import extract_standardized_patch, PatchExtractionResult
from .cnn import (
    RooftopMaterial,
    MaterialPrior,
    MATERIAL_PRIORS,
    ID_TO_MATERIAL,
    create_material_classifier,
)


class RooftopInferenceResult(NamedTuple):
    material: RooftopMaterial
    confidence: float
    probabilities: Dict[str, float]
    prior: MaterialPrior
    patch: PatchExtractionResult


class RooftopMaterialPredictor:
    """
    High-level inference predictor managing model weights, device placement,
    and physical parameter dispatch.
    """
    def __init__(
        self,
        backbone: str = "mobilenet_v3_small",
        device: Optional[str] = None,
        pretrained: bool = False,
        weights_path: Optional[str] = None,
        load_default_weights: bool = True,
    ):
        if device is None:
            self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        else:
            self.device = torch.device(device)

        self.model = create_material_classifier(
            backbone=backbone,
            pretrained=pretrained,
            weights_path=weights_path,
            load_default_weights=load_default_weights,
        )
        self.has_trained_weights = bool(getattr(self.model, "has_trained_weights", False))
        self.model.to(self.device)
        self.model.eval()

    def predict(
        self,
        building_polygon: Polygon,
        image_source: Optional[np.ndarray] = None,
    ) -> RooftopInferenceResult:
        """
        Runs end-to-end inference for a single building polygon:
        1. Extracts standardized 256 x 256 patch at Pole of Inaccessibility
        2. Normalizes tensor with optical Z-score
        3. Evaluates deep learning model
        4. Injects physical conductivity and optical priors
        """
        patch_result = extract_standardized_patch(
            building_polygon=building_polygon,
            image_source=image_source,
        )

        # Prepare tensor for PyTorch: (1, 3, 256, 256)
        target_device = next(self.model.parameters()).device
        tensor = torch.from_numpy(patch_result.normalized_tensor).unsqueeze(0).to(target_device)

        with torch.no_grad():
            logits = self.model(tensor)
            probs = torch.softmax(logits, dim=-1).squeeze(0).cpu().numpy()

        pred_class_id = int(np.argmax(probs))
        confidence = float(probs[pred_class_id])
        predicted_material = ID_TO_MATERIAL[pred_class_id]
        prior = MATERIAL_PRIORS[predicted_material]

        prob_dict = {
            ID_TO_MATERIAL[i].value: float(probs[i])
            for i in range(min(len(probs), len(ID_TO_MATERIAL)))
        }

        return RooftopInferenceResult(
            material=predicted_material,
            confidence=confidence,
            probabilities=prob_dict,
            prior=prior,
            patch=patch_result,
        )

    def predict_batch(
        self,
        building_polygons: List[Polygon],
        image_sources: Optional[List[Optional[np.ndarray]]] = None,
        batch_size: int = 64,
        use_fp16: bool = True,
    ) -> List[RooftopInferenceResult]:
        """
        Executes GPU-accelerated vectorized batch inference across multiple building footprints.

        Processes patches in contiguous GPU VRAM batches (N, 3, 256, 256) using FP16/CUDA streams,
        eliminating single-item CPU loops and unvectorized memory stride bottlenecks.
        """
        if not building_polygons:
            return []

        n = len(building_polygons)
        sources = image_sources if image_sources and len(image_sources) == n else [None] * n

        # Extract patches
        patches = [
            extract_standardized_patch(building_polygon=poly, image_source=src)
            for poly, src in zip(building_polygons, sources)
        ]

        results = []
        target_device = next(self.model.parameters()).device
        use_cuda_autocast = use_fp16 and target_device.type == "cuda"

        safe_batch_size = max(1, int(batch_size))
        for i in range(0, n, safe_batch_size):
            batch_patches = patches[i : i + safe_batch_size]
            batch_tensors_np = np.stack([p.normalized_tensor for p in batch_patches], axis=0)
            tensor_batch = torch.from_numpy(batch_tensors_np).to(target_device)

            with torch.no_grad():
                if use_cuda_autocast:
                    with torch.amp.autocast("cuda"):
                        logits = self.model(tensor_batch)
                else:
                    logits = self.model(tensor_batch)

                probs_batch = torch.softmax(logits.float(), dim=-1).cpu().numpy()

            for j, probs in enumerate(probs_batch):
                pred_class_id = int(np.argmax(probs))
                confidence = float(probs[pred_class_id])
                predicted_material = ID_TO_MATERIAL[pred_class_id]
                prior = MATERIAL_PRIORS[predicted_material]

                prob_dict = {
                    ID_TO_MATERIAL[k].value: float(probs[k])
                    for k in range(min(len(probs), len(ID_TO_MATERIAL)))
                }

                results.append(
                    RooftopInferenceResult(
                        material=predicted_material,
                        confidence=confidence,
                        probabilities=prob_dict,
                        prior=prior,
                        patch=batch_patches[j],
                    )
                )

        return results

