"""
Sub-Meter Rooftop Texture & Material CNN Pipeline.

Implements the neural network architectures and patch extraction pipelines
derived by Ankita Singh and Jibitesh Kumar Mishra in Research Update #14:
- 5 Discrete Rooftop Substrates & Physical Thermal Priors
- MobileNetV3-Small (High-Throughput Citywide Batch Processing)
- ResNet-18 (Deep Residual Feature Extraction)
- Standardized 76.8 m x 76.8 m (256x256 px at 30 cm GSD) Patch Extraction
- Pole of Inaccessibility (PIA) centering to prevent non-convex centroid failure
"""

from .patch_extractor import (
    extract_standardized_patch,
    normalize_patch_tensor,
    PatchExtractionResult,
)
from .cnn import (
    RooftopMaterial,
    MaterialPrior,
    MATERIAL_PRIORS,
    MobileNetV3Classifier,
    ResNet18Classifier,
    create_material_classifier,
)
from .inference import (
    RooftopInferenceResult,
    RooftopMaterialPredictor,
)

__all__ = [
    "extract_standardized_patch",
    "normalize_patch_tensor",
    "PatchExtractionResult",
    "RooftopMaterial",
    "MaterialPrior",
    "MATERIAL_PRIORS",
    "MobileNetV3Classifier",
    "ResNet18Classifier",
    "create_material_classifier",
    "RooftopInferenceResult",
    "RooftopMaterialPredictor",
]
