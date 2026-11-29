"""
Sub-Meter Rooftop Material CNN Architectures and Physical Priors.

This module implements the 5-class substrate classification backbones
derived by Ankita Singh and Jibitesh Kumar Mishra in Research Update #14:
1. Material Prior Knowledge Base (U_mat, specular parameters, coating compatibility)
2. MobileNetV3-Small (High-Throughput Citywide Batch Processing)
3. ResNet-18 (Deep Residual Hierarchical Texture Extraction)
4. Dual-Path Physics Dispatch (Diffuse vs Specular Cook-Torrance Routing)
"""

from enum import Enum
from pathlib import Path
from typing import Dict, NamedTuple, Optional
import torch
import torch.nn as nn
from torchvision.models import mobilenet_v3_small, resnet18, MobileNet_V3_Small_Weights, ResNet18_Weights


DEFAULT_WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"


class RooftopMaterial(str, Enum):
    REINFORCED_CONCRETE = "Reinforced Concrete Slab"
    CORRUGATED_METAL = "Corrugated Industrial Metal"
    CLAY_TILE = "Clay / Terracotta Tile"
    GREEN_ROOF = "Green / Vegetated Roof"
    COOL_MEMBRANE = "High-Albedo / Cool Membrane"
    SOLAR_PV_ARRAY = "Solar PV Array / Photovoltaic"


class MaterialPrior(NamedTuple):
    material: RooftopMaterial
    class_id: int
    u_mat: float                  # Thermal conductance (W/m2K)
    is_specular: bool             # Whether substrate triggers Cook-Torrance ray tracing
    roughness_m: float            # Microfacet roughness
    ks: float                     # Specular weight fraction
    kd: float                     # Diffuse weight fraction
    refractive_index_n: float     # Optical refractive index
    blocks_white_paint: bool      # True for living vegetation
    recommended_intervention: str # Approved municipal coating technology


# Physical priors verified against empirical literature and Research Update #14
MATERIAL_PRIORS: Dict[RooftopMaterial, MaterialPrior] = {
    RooftopMaterial.REINFORCED_CONCRETE: MaterialPrior(
        material=RooftopMaterial.REINFORCED_CONCRETE,
        class_id=0,
        u_mat=3.2,
        is_specular=False,
        roughness_m=0.55,
        ks=0.05,
        kd=0.95,
        refractive_index_n=1.52,
        blocks_white_paint=False,
        recommended_intervention="Elastomeric Acrylic / Broken China Mosaic Coating",
    ),
    RooftopMaterial.CORRUGATED_METAL: MaterialPrior(
        material=RooftopMaterial.CORRUGATED_METAL,
        class_id=1,
        u_mat=50.0,
        is_specular=True,  # Triggers Cook-Torrance glint subtraction
        roughness_m=0.15,
        ks=0.65,
        kd=0.35,
        refractive_index_n=1.85,
        blocks_white_paint=False,
        recommended_intervention="Anti-Rust Solar Reflective Primer or Elevated PV Pergola",
    ),
    RooftopMaterial.CLAY_TILE: MaterialPrior(
        material=RooftopMaterial.CLAY_TILE,
        class_id=2,
        u_mat=2.0,
        is_specular=False,
        roughness_m=0.45,
        ks=0.15,
        kd=0.85,
        refractive_index_n=1.60,
        blocks_white_paint=False,
        recommended_intervention="NIR-Reflective Transparent Cool Glaze (Preserves Heritage Color)",
    ),
    RooftopMaterial.GREEN_ROOF: MaterialPrior(
        material=RooftopMaterial.GREEN_ROOF,
        class_id=3,
        u_mat=1.0,
        is_specular=False,
        roughness_m=0.70,
        ks=0.02,
        kd=0.98,
        refractive_index_n=1.40,
        blocks_white_paint=True,  # Never paint over living plants!
        recommended_intervention="Preserve Living Vegetation (Existing Passive Evapotranspiration)",
    ),
    RooftopMaterial.COOL_MEMBRANE: MaterialPrior(
        material=RooftopMaterial.COOL_MEMBRANE,
        class_id=4,
        u_mat=2.5,
        is_specular=False,
        roughness_m=0.30,
        ks=0.10,
        kd=0.90,
        refractive_index_n=1.50,
        blocks_white_paint=True,  # Already reflective
        recommended_intervention="Maintenance Inspection / Maintain High Albedo",
    ),
    RooftopMaterial.SOLAR_PV_ARRAY: MaterialPrior(
        material=RooftopMaterial.SOLAR_PV_ARRAY,
        class_id=5,
        u_mat=1.5,
        is_specular=True,  # Glass PV panel specular reflection
        roughness_m=0.10,
        ks=0.40,
        kd=0.60,
        refractive_index_n=1.55,
        blocks_white_paint=True,  # Never paint white over solar panels!
        recommended_intervention="Preserve Solar PV Array (+12% Bifacial Clean Energy Yield)",
    ),
}

ID_TO_MATERIAL: Dict[int, RooftopMaterial] = {
    prior.class_id: material for material, prior in MATERIAL_PRIORS.items()
}


class MobileNetV3Classifier(nn.Module):
    """
    MobileNetV3-Small Backbone for high-throughput citywide inference across 100k+ buildings.
    Uses Inverted Residual blocks, Hard-Swish activations, and Squeeze-and-Excitation attention.
    """
    def __init__(self, num_classes: int = 6, pretrained: bool = False):
        super().__init__()
        weights = MobileNet_V3_Small_Weights.DEFAULT if pretrained else None
        self.backbone = mobilenet_v3_small(weights=weights)

        # Replace classification head
        in_features = self.backbone.classifier[3].in_features
        self.backbone.classifier[3] = nn.Linear(in_features, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.backbone(x)


class ResNet18Classifier(nn.Module):
    """
    ResNet-18 Backbone for deep residual texture extraction across fine corrugation fluting.
    Identity shortcut connections prevent vanishing gradients.
    """
    def __init__(self, num_classes: int = 6, pretrained: bool = False):
        super().__init__()
        weights = ResNet18_Weights.DEFAULT if pretrained else None
        self.backbone = resnet18(weights=weights)

        # Replace classification head
        in_features = self.backbone.fc.in_features
        self.backbone.fc = nn.Linear(in_features, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.backbone(x)


def _normalize_backbone_name(backbone: str) -> str:
    b = backbone.lower().strip()
    if b in {"mobilenet", "mobilenet_v3", "mobilenet_v3_small"}:
        return "mobilenet_v3_small"
    if b in {"resnet", "resnet18", "resnet_18"}:
        return "resnet18"
    raise ValueError(f"Unknown backbone: '{backbone}'. Choose 'mobilenet_v3_small' or 'resnet18'.")


def get_default_weights_path(backbone: str) -> Path:
    """Returns canonical checkpoint path for trained OpenAlbedo rooftop weights."""
    canon = _normalize_backbone_name(backbone)
    filename = "mobilenet_v3_small_rooftop.pth" if canon == "mobilenet_v3_small" else "resnet18_rooftop.pth"
    return DEFAULT_WEIGHTS_DIR / filename


def create_material_classifier(
    backbone: str = "mobilenet_v3_small",
    pretrained: bool = False,
    num_classes: int = 5,
    weights_path: Optional[str] = None,
    load_default_weights: bool = True,
) -> nn.Module:
    """
    Factory method initializing the requested neural backbone in evaluation mode.
    Automatically loads fine-tuned OpenAlbedo weights when present on disk.
    """
    canon = _normalize_backbone_name(backbone)

    ckpt_to_load: Optional[Path] = None
    if weights_path:
        ckpt_to_load = Path(weights_path)
        if not ckpt_to_load.exists():
            raise FileNotFoundError(f"Requested model weights not found: {ckpt_to_load}")
    elif load_default_weights:
        default_ckpt = get_default_weights_path(canon)
        if default_ckpt.exists():
            ckpt_to_load = default_ckpt

    # Skip downloading ImageNet weights when a local checkpoint is immediately loaded
    use_pretrained = bool(pretrained and ckpt_to_load is None)
    if canon == "mobilenet_v3_small":
        model = MobileNetV3Classifier(num_classes=num_classes, pretrained=use_pretrained)
    else:
        model = ResNet18Classifier(num_classes=num_classes, pretrained=use_pretrained)

    if ckpt_to_load is not None and ckpt_to_load.exists():
        try:
            ckpt = torch.load(str(ckpt_to_load), map_location="cpu", weights_only=True)
        except Exception:
            ckpt = torch.load(str(ckpt_to_load), map_location="cpu", weights_only=False)
        state_dict = ckpt["state_dict"] if isinstance(ckpt, dict) and "state_dict" in ckpt else ckpt
        clean_state_dict = {
            (k[7:] if k.startswith("module.") else k): v
            for k, v in state_dict.items()
        }
        model.load_state_dict(clean_state_dict)
        model.has_trained_weights = True
    else:
        model.has_trained_weights = False

    model.eval()
    return model
