"""
Ground Mobile Photo-Verification & Cryptographic Proof-of-Cooling Attestation Engine.
Allows homeowners and community groups to upload smartphone photos of newly painted roofs,
verifying optical reflectance via client-side vision heuristics and issuing instant
cryptographic Proof-of-Cooling attestations for municipal rebates and carbon credits.
"""

import hashlib
import io
import math
import time
from typing import Dict, Any, NamedTuple
import numpy as np
from PIL import Image

from openalbedo.core.radiometry import inverse_srgb_linearization


class ProofOfCoolingResult(NamedTuple):
    verification_status: str     # "VERIFIED_HIGH_ALBEDO" | "REJECTED_LOW_REFLECTANCE"
    estimated_albedo: float
    confidence_score: float
    proof_of_cooling_hash: str
    attestation_timestamp: float


def verify_cool_roof_photo_attestation(
    image_bytes: bytes,
    claimed_albedo: float = 0.75,
    min_albedo_threshold: float = 0.60,
) -> ProofOfCoolingResult:
    """
    Verifies smartphone photo of newly painted cool roof and generates cryptographic attestation.
    """
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    arr = np.array(img, dtype=np.float64)

    # Analyze central cropped region of the rooftop photo (center 50%)
    h, w, _ = arr.shape
    crop = arr[int(h * 0.25) : int(h * 0.75), int(w * 0.25) : int(w * 0.75)]

    if min(h, w) < 4 or crop.size == 0:
        # Tiny images have no meaningful central crop; np.mean([]) would emit
        # NaN and mint an attestation that downstream JSON consumers cannot use.
        estimated_a = 0.0
        status = "REJECTED_INVALID_IMAGE"
        confidence = 0.0
    else:
        linear_crop = inverse_srgb_linearization(crop)
        estimated_a = float(np.mean(linear_crop))
        is_verified = estimated_a >= min_albedo_threshold
        status = "VERIFIED_HIGH_ALBEDO" if is_verified else "REJECTED_LOW_REFLECTANCE"
        confidence = min(0.99, max(0.50, estimated_a / max(0.01, claimed_albedo)))

    # Cryptographic attestation hash. Bind it to the actual photo bytes so a
    # hash cannot be replayed with a different image at the same instant.
    image_digest = hashlib.sha256(image_bytes).hexdigest()
    now_ts = time.time()
    payload = f"{status}:{estimated_a:.4f}:{claimed_albedo:.4f}:{now_ts}:{image_digest}"
    proof_hash = "poc_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    return ProofOfCoolingResult(
        verification_status=status,
        estimated_albedo=round(estimated_a, 4),
        confidence_score=round(confidence, 4),
        proof_of_cooling_hash=proof_hash,
        attestation_timestamp=now_ts,
    )
