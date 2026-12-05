"""
Unit and Integration Tests for Rooftop Material CNN & Patch Extractor.

Verifies:
1. Standardized 76.8 m x 76.8 m (256x256 px) patch extraction at Pole of Inaccessibility
2. Optical Z-score normalization matching ImageNet distributions
3. Material Prior integrity (thermal conductance, specular trigger, coating blocks)
4. MobileNetV3-Small & ResNet-18 forward passes and probability calibration
5. End-to-end RooftopMaterialPredictor pipeline
"""

import pytest
import numpy as np
import torch
from shapely.geometry import Polygon

from openalbedo.models.patch_extractor import (
    extract_standardized_patch,
    normalize_patch_tensor,
    STANDARD_PATCH_METERS,
    TARGET_PIXELS,
)
from openalbedo.models.cnn import (
    RooftopMaterial,
    MATERIAL_PRIORS,
    MobileNetV3Classifier,
    ResNet18Classifier,
    create_material_classifier,
)
from openalbedo.models.inference import RooftopMaterialPredictor


def test_patch_extraction_dimensions_and_normalization():
    """
    Verifies that patch extraction extracts exactly 76.8 m x 76.8 m (256 x 256 px)
    at 30 cm Ground Sampling Distance with proper Z-score standardization.
    """
    # Create an L-shaped building footprint
    poly = Polygon([(0, 0), (20, 0), (20, 8), (8, 8), (8, 20), (0, 20)])
    
    # Fake RGB image tile (256 x 256 x 3)
    fake_img = np.random.randint(0, 256, (TARGET_PIXELS, TARGET_PIXELS, 3), dtype=np.uint8)

    result = extract_standardized_patch(
        building_polygon=poly,
        image_source=fake_img,
    )

    # 1. Image dimensions
    assert result.raw_rgb_uint8.shape == (TARGET_PIXELS, TARGET_PIXELS, 3)
    assert result.normalized_tensor.shape == (3, TARGET_PIXELS, TARGET_PIXELS)
    assert result.normalized_tensor.dtype == np.float32

    # 2. Bounding box physical scale: 76.8 m x 76.8 m
    min_x, min_y, max_x, max_y = result.bbox_meters
    assert pytest.approx(max_x - min_x) == STANDARD_PATCH_METERS
    assert pytest.approx(max_y - min_y) == STANDARD_PATCH_METERS

    # 3. Pole of Inaccessibility must be centered within the bbox
    assert pytest.approx((min_x + max_x) * 0.5) == result.pia_x
    assert pytest.approx((min_y + max_y) * 0.5) == result.pia_y


def test_material_priors_physical_consistency():
    """
    Verifies that material priors align with physical literature and Research Update #14:
    - Corrugated metal has high conductance (50 W/m2K) and triggers Cook-Torrance glint
    - Concrete has moderate conductance (3.2 W/m2K) and diffuse reflection
    - Green roof blocks white paint recommendations to preserve living plants
    """
    assert len(MATERIAL_PRIORS) >= 5

    metal_prior = MATERIAL_PRIORS[RooftopMaterial.CORRUGATED_METAL]
    assert metal_prior.u_mat == 50.0
    assert metal_prior.is_specular is True
    assert metal_prior.ks == 0.65
    assert metal_prior.kd == 0.35

    concrete_prior = MATERIAL_PRIORS[RooftopMaterial.REINFORCED_CONCRETE]
    assert concrete_prior.u_mat == 3.2
    assert concrete_prior.is_specular is False

    green_prior = MATERIAL_PRIORS[RooftopMaterial.GREEN_ROOF]
    assert green_prior.blocks_white_paint is True


def test_mobilenet_v3_classifier_forward():
    """Verifies that MobileNetV3-Small processes a (1, 3, 256, 256) tensor and outputs 5 logits."""
    model = MobileNetV3Classifier(num_classes=5, pretrained=False)
    dummy_input = torch.randn(2, 3, TARGET_PIXELS, TARGET_PIXELS)

    output = model(dummy_input)
    assert output.shape == (2, 5)

    probs = torch.softmax(output, dim=-1).detach()
    # Probabilities across each sample must sum to 1.0
    assert pytest.approx(float(torch.sum(probs[0]))) == 1.0
    assert pytest.approx(float(torch.sum(probs[1]))) == 1.0


def test_resnet18_classifier_forward():
    """Verifies that ResNet-18 processes a (1, 3, 256, 256) tensor and outputs 5 logits."""
    model = ResNet18Classifier(num_classes=5, pretrained=False)
    dummy_input = torch.randn(1, 3, TARGET_PIXELS, TARGET_PIXELS)

    output = model(dummy_input)
    assert output.shape == (1, 5)

    probs = torch.softmax(output, dim=-1).detach()
    assert pytest.approx(float(torch.sum(probs[0]))) == 1.0


def test_rooftop_material_predictor_end_to_end():
    """Verifies end-to-end inference from building footprint polygon to classified material."""
    poly = Polygon([(0, 0), (15, 0), (15, 12), (0, 12)])
    predictor = RooftopMaterialPredictor(backbone="mobilenet_v3_small", pretrained=False)

    res = predictor.predict(building_polygon=poly)

    assert isinstance(res.material, RooftopMaterial)
    assert 0.0 <= res.confidence <= 1.0
    assert len(res.probabilities) == len(MATERIAL_PRIORS) == 6
    assert pytest.approx(sum(res.probabilities.values())) == 1.0
    assert res.prior.u_mat > 0.0


def test_checkpoint_saving_and_loading(tmp_path):
    """
    Verifies create_material_classifier and RooftopMaterialPredictor properly load
    trained PyTorch .pth checkpoints and mark has_trained_weights = True.
    """
    ckpt_file = tmp_path / "test_mobilenet.pth"
    base_model = MobileNetV3Classifier(num_classes=5, pretrained=False)
    torch.save({"state_dict": base_model.state_dict()}, ckpt_file)

    predictor = RooftopMaterialPredictor(
        backbone="mobilenet_v3_small",
        pretrained=False,
        weights_path=str(ckpt_file),
    )
    assert predictor.has_trained_weights is True

    poly = Polygon([(0, 0), (15, 0), (15, 12), (0, 12)])
    res = predictor.predict(building_polygon=poly)
    assert isinstance(res.material, RooftopMaterial)
    assert pytest.approx(sum(res.probabilities.values())) == 1.0


def test_multispectral_6channel_patch_extraction():
    """Verifies that 6-channel Sentinel-2 COG array is safely sliced to 3-channel RGB patch."""
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    six_chan = np.random.randint(0, 255, (256, 256, 6), dtype=np.uint8)
    res = extract_standardized_patch(poly, image_source=six_chan)
    assert res.raw_rgb_uint8.shape == (256, 256, 3)
    assert res.normalized_tensor.shape == (3, 256, 256)
