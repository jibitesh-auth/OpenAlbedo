# Scientific Publishing & Research Paper Roadmap
Project: OpenAlbedo
Target Venues: Nature Communications, Remote Sensing of Environment (RSE), Building and Environment, IEEE TGRS

================================================================================
PAPER 1: PLANETARY-SCALE REMOTE SENSING ARCHITECTURE
================================================================================
Working Title:
"Democratizing Sub-Meter Urban Albedo: Causal Radiometric Calibration and 3D Canyon Gating from Open Earth Observation"

Target Venue: Remote Sensing of Environment (RSE) or Nature Communications

Core Scientific Contributions:
1. Economic Democratization: Demonstrating that public ESRI World Imagery (30-50 cm)
   plus open Copernicus Sentinel-2 L2A can replace expensive commercial satellite tasking
   ($20-$35+/km2), with inverse-sRGB linearization resolving display gamma distortion.
2. Causal Real-Time Calibration (CARE): Proving that causal exponential recency decay
   eliminates the 50-day future-look dependency of classical temporal medians, enabling
   real-time tracking of municipal cool-roof rollouts.
3. Shadow-Harmonized Convolutional Calibration (SH-CC): A Rayleigh blue-scatter ratio
   method to eliminate denominator collapse and ratio spikes caused by asynchronous flyovers.
4. Zero-DSM 3-Tier Geometry Framework: Proving that inward morphological polygon erosion
   isolates the unshadowed core, matching 3D stereo DSM accuracy (RMSE ≈ 0.04) without
   commercial elevation models.
5. Urban Canyon Heat Trapping Gating: The analytical Sky View Factor (SVF) boundary
   condition that prevents diffuse high-albedo coatings from becoming street-level heat traps.

================================================================================
PAPER 2: URBAN BIOMETEOROLOGY & INDOOR THERMODYNAMICS
================================================================================
Working Title:
"From Orbit to Indoor Survival: Satellite Simulation of Domestic Wet-Bulb Stress in Unconditioned Urban Settlements via the Mishra-Singh Coupling"

Target Venue: Building and Environment or The Lancet Planetary Health

Core Scientific Contributions:
1. Decoupled Space-to-Indoor Pipeline: First framework coupling 30 cm orbital reflectance
   and a sub-meter texture CNN directly to indoor physiological heat stress without
   altering upstream satellite radiometry.
2. The Mishra-Singh Dimensionless Admittance (Pi_MS): Derivation of a closed-form
   analytical parameter balancing downward ceiling solar flux with natural ventilation
   and building envelope sinks.
3. The "Indoor Humidity Paradox" Formulation: Demonstrating why indoor relative humidity
   suppression under ceiling radiator heating masks lethal wet-bulb temperatures in
   informal tin housing.
4. Bhubaneswar Citywide Pilot (128,421 Buildings): Empirical demonstration that
   prioritizes cool-roof rollouts by human survivability (Delta_T_wb,in) rather than optical
   surface albedo alone, demonstrating how heat equity can be prioritized in the Global South.

================================================================================
PAPER 3: COMPUTER VISION & OPTICAL PHYSICS
================================================================================
Working Title:
"Sub-Meter Rooftop Material Identification and Microfacet Glint Inversion for Urban Albedo Mapping"

Target Venue: IEEE Transactions on Geoscience and Remote Sensing (TGRS) or CVPR EarthVision

Core Scientific Contributions:
1. Dual-Backbone Substrate Classifier: MobileNetV3-Small & ResNet-18 benchmarked on 5
   discrete urban roof substrates using Pole of Inaccessibility (PIA) normalized patches.
2. Analytical Cook-Torrance Microfacet Glint Subtraction: Eliminating false-positive
   cool-roof classifications on corrugated galvanized metal and glazed tiles from near-nadir satellites.
3. Intelligent Retrofit Policy Routing: Automated structural and chemical screening
   (protecting living green roofs and heritage terracotta tiles from destructive white-coating interventions).
4. Empirical Ablation Benchmark (450 Real 30 cm Multi-City Patches, Spatially Disjoint Holdout):
   - MobileNetV3-Small (1.52M params, 5.94 MB): 74.74% val accuracy, 0.7502 Macro-F1, 14.95 ms/building CPU.
   - ResNet-18: 68.4% val accuracy, 0.675 Macro-F1, 38.09 ms/building CPU.
   - Top per-class F1 on MobileNetV3: Reinforced Concrete (0.875, 1.000 precision), Cool Membrane (0.842), Clay Tile (0.800).
