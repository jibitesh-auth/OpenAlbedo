# OpenAlbedo Research Journal & Co-Founder Log
Founders: Jibitesh Kumar Mishra, Ankita Singh
Project: OpenAlbedo (Urban Reflection Explorer & Indoor Microclimate Simulator)
Location / Testbed: Bhubaneswar, Odisha, India (128,421 Building Footprints Baseline)
Started: November 2026

================================================================================
1. EXECUTIVE MISSION & SCIENTIFIC PHILOSOPHY
================================================================================
OpenAlbedo is built to democratize high-resolution urban climate intelligence.
While prior literature (e.g., Fork et al., Nature Communications 2026) established
sub-meter albedo downscaling using commercial satellite tasking ($20-$35+/km2),
OpenAlbedo eliminates this economic barrier by fusing public ESRI World Imagery
(30-50 cm) with open Copernicus Sentinel-2 (10 m), while extending the physical
boundary from outdoor rooftops directly into indoor human wet-bulb survivability
via CRIMS.

================================================================================
2. CORE ARCHITECTURAL PILLARS & MATHEMATICAL BENCHMARKS
================================================================================

Pillar 1: Radiometric & Spectral Normalization (Tiers 1-3)
--------------------------------------------------------------------------------
1. Inverse-sRGB Linearization:
   h_linear = (DN / 255) ^ 2.2
   Rationale: Cancels non-linear gamma display compression inherent in pre-rendered
   8-bit web tiles before convolutional kernel averaging.

2. Spatial/Spectral Decoupling:
   - Spatial stencil: ITU-R BT.601 relative luminance:
     h(x,y) = 0.299*R + 0.587*G + 0.114*B
   - Radiometric truth: Sentinel-2 broadband albedo:
     l(x,y) = sum(w_i * Band_i) + c
     (Bonafoni & Sekertekin 2020 coefficients across B2, B3, B4, B8, B11, B12).

3. Shadow-Harmonized Convolutional Calibration (SH-CC):
   - Deep Rayleigh blue-scatter shadow detection:
     M_shadow(x,y) = 1 if (B - R) / (B + R + eps) > tau_shadow
   - Masked sunlit convolution prevents denominator collapse and ratio spikes:
     h_lit = [kc * (h * W)] / [kc * W + eps]
     c_lit(x,y) = [(kc * l) / h_lit] * h(x,y)

4. CARE (Causal Adaptive Radiometric Engine):
   - Purely causal historical lookback: D0 - delta_t -> D0
   - Exponential recency decay:
     w_i = exp(-lambda * delta_t_i), where lambda ≈ 0.05
   - Dynamic lookback adaptation (30 days -> 60 days -> 90 days) for persistent
     monsoon cloud cover.
   - Master reference: Co-registers every Sentinel-2 pass to ESRI master before
     temporal stacking.


Pillar 2: 3-Tier Geometry & Microclimate Canyon Gating
--------------------------------------------------------------------------------
1. Tier 1 (Zero-DSM Statistical Proxy - ~90% Buildings):
   - P_core = Erode(P_building, 1.0 m)
     Strips parapets, eaves, and off-nadir facade lean.
   - Spatial median over P_core balances positive sunward slope with shaded leeward
     slope, matching 3D DSM accuracy (RMSE ≈ 0.04) without elevation meshes.

2. Tier 2 (Urban Canyon Gating - 100% Buildings):
   - Sky View Factor:
     SVF ≈ cos(arctan(2*H / W))
     Where H is building height (from Open Buildings 2.5D) and W is street width.
   - Intervention Safety Gate:
     - If SVF >= 0.35 (Open Sky): Diffuse white cool-roof coatings approved.
     - If SVF < 0.35 (Deep Canyon Heat Trap): Diffuse white coatings blocked to
       prevent lateral street heating. Reroutes to terrace gardens, PV pergolas,
       or retroreflective micro-prisms (70 deg - 90 deg).

3. Tier 3 (Monocular Micro-Geometry Inversion - ~10% Pitched Roofs):
   - Trigger: Core pixel variance sigma_core > 0.12 or ridge line detected.
   - Metric3D / UNet normal estimation n = [nx, ny, nz] + RANSAC plane clustering
     to discard HVAC/clutter.
   - Lambertian tilt inversion:
     alpha_surface = alpha_image * [D*(k . s) + I] / [D*(n . s) + I]
     Where D = 0.85 (direct), I = 0.15 (diffuse), k = [0,0,1], s = solar vector.


Pillar 3: Sub-Meter Texture CNN & Cook-Torrance Glint Inversion
--------------------------------------------------------------------------------
1. Feature Extraction:
   - 76.8 m x 76.8 m patch centered on Pole of Inaccessibility (PIA) at 30 cm GSD
     (256 x 256 pixels).
   - Optical Z-score normalization: X_norm = (X - mean) / std.

2. Substrate Classes & Registered Physical Priors:
   - Reinforced Concrete Slab: U_mat = 3.2 W/m2K, diffuse
   - Corrugated Industrial Metal: U_mat = 50.0 W/m2K, ks = 0.65, specular trigger
   - Clay / Terracotta Tile: U_mat = 2.0 W/m2K, NIR cool glaze routing
   - Green / Vegetated Roof: U_mat = 1.0 W/m2K, white paint strictly blocked
   - High-Albedo / Cool Membrane: U_mat = 2.5 W/m2K, maintenance inspection

3. Cook-Torrance Glint Inversion (for Metal Roofs):
   - Half-vector: H = normalize(L + V), where L = sun vector, V = sensor vector.
   - Specular BRDF:
     f_spec = (D * F * G) / [4 * (N . L) * (N . V)]
   - Specular intensity: I_spec = ks * f_spec * (N . L)
   - Diffuse recovery: alpha_surface = max(0.10, alpha_base - I_spec)


Pillar 4: CRIMS (Coupled Rooftop-to-Indoor Microclimate Simulator)
--------------------------------------------------------------------------------
1. One-Way Decoupled Interface:
   Satellite radiometry is never altered by indoor thermal assumptions.

2. Mishra-Singh Number (Pi_MS):
   Pi_MS = U_assembly / (G_vent + G_env + U_assembly)
   - U_mat ≈ 50.0 W/m2K (metal sheet) vs. 3.2 W/m2K (concrete slab).
   - 1 / U_assembly = 1 / h_eff,ext + 1 / U_mat + 1 / h_in (h_in = 8.29 W/m2K).
   - h_eff,ext = h_conv,ext + SVF * h_rad,ext.
   - G_vent = H * (ACH / 3600) * rho_Cp (rho_Cp ≈ 1200 J/m3K).
   - G_env = [(A_wall * U_wall) + (A_floor * U_floor)] / A_roof.

3. Indoor Dry-Bulb Temperature:
   Delta_T_solar = [(1 - c) * I_solar * cos(theta_z)] / h_eff,ext
   Delta_T_in = Pi_MS * Delta_T_solar
   T_in = T_amb + Delta_T_in

4. Indoor Humidity & Wet-Bulb Stress (Resolving the Indoor Humidity Paradox):
   - Daytime passive ventilation vapor equilibrium: e_in ≈ e_amb.
   - Arden Buck formula for saturation vapor pressure:
     e_sat(T) = 0.61121 * exp[(18.678 - T / 234.5) * (T / (257.14 + T))]  (in kPa)
     e_amb = (RH_amb / 100) * e_sat(T_amb)
   - Indoor relative humidity suppression:
     RH_in = RH_amb * [e_sat(T_amb) / e_sat(T_in)]
   - Stull empirical wet-bulb equation converts (T_in, RH_in) -> T_wb,in.
   - Indoor Wet-Bulb Stress Exceedance:
     Delta_T_wb,in = T_wb,in - T_wb,amb

5. Peak 2:00 PM ACE Extrapolation:
   - Clear-sky irradiance at 2:00 PM via NOAA SPA: G_peak ≈ 1,000 W/m2.
   - Rejected heat flux: Delta_Phi = max(0, 0.55 - alpha_surface) * G_peak.
   - Microclimate drop: Delta_T = 4 * [Total Effective Cool Area / City Area].

================================================================================
3. EMPIRICAL TESTBED BENCHMARKS (BHUBANESWAR FIELD CASE STUDY)
================================================================================
Target: May Heatwave in Bhubaneswar (20.296 N, 85.824 E)
Inputs:
- T_amb = 41.5 C, RH_amb = 55.0%, I_solar = 920 W/m2, cos(theta_z) = 0.951
- c = 0.18 (weathered corrugated tin), U_mat = 50.0 W/m2K, SVF = 0.85, ACH = 3.0 hr-1
- Dimensions: A_roof = 20 m2, H = 2.6 m, A_wall = 46.8 m2, A_floor = 20 m2
- Envelopes: U_wall = 2.4 W/m2K, U_floor = 1.2 W/m2K

Calculated Benchmark Values:
- h_eff,ext = 14.92 W/m2K
- U_assembly = 4.816 W/m2K
- G_env = 6.816 W/m2K, G_vent = 2.60 W/m2K -> G_loss = 9.416 W/m2K
- Pi_MS = 0.3384
- Baseline:
  q_abs = 717.4 W/m2
  Delta_T_solar = 48.1 C
  Delta_T_in = +16.27 C -> T_in = 57.8 C
  e_amb = 4.385 kPa -> RH_in = 24.5%
  T_wb,in = 34.8 C (Ambient T_wb,amb = 32.1 C -> Exceedance = +2.7 C)
- Cool-Roof Retrofit (c = 0.72):
  T_in drops to 47.1 C (10.7 C relief)
  T_wb,in drops to 32.9 C (1.9 C relief)

================================================================================
4. VERIFIED IMPLEMENTATION MILESTONES (ALL 32 TESTS PASSING)
================================================================================
- Sprint 1: Core Physics & Thermodynamics (openalbedo/core/)
  14 tests passing in 3.37s. Verified against Bhubaneswar & Boulder benchmarks.
- Sprint 2: Deep Learning Substrate Classifier & Decision Engine (openalbedo/models/, openalbedo/engine/)
  7 tests passing. Verified patch extraction (PIA centering, 76.8m x 76.8m at 30cm GSD),
  MobileNetV3-Small & ResNet-18 forward inference, and urban canyon SVF safety gating.
- Sprint 3: Production FastAPI REST API (openalbedo/api/)
  6 tests passing. Verified /health, /api/v1/materials, single parcel simulation,
  batch portfolio deployment scenarios (Scenarios I, II, III), and /dashboard Web assets.
- Sprint 4: Dual Ingestion Layer (openalbedo/ingestion/)
  5 tests passing. Verified EarthEngineConnector status, automated GEE Code Editor
  JavaScript / Python script generation, OpenSTACClient query structuring with CARE
  recency weighting, and ESRI World Imagery sub-meter tile math.

Total Verified Test Suite: 32 out of 32 tests passing with zero errors across all modules.

================================================================================
5. STRATEGIC ARCHITECTURAL DECISIONS: THE DUAL-ENGINE HYBRID STRATEGY
================================================================================
Date: November 25, 2026
Discussion: Google Earth Engine (GEE) vs. Standalone Open Source

Decision Summary:
We adopt a "Dual-Engine Hybrid" Architecture:
1. Google Earth Engine Mode (openalbedo.ingestion.gee):
   - First-class cloud connector for users with GEE / Google Cloud projects.
   - Computes planetary Sentinel-2 Level-2A temporal medians and Cloud Score Plus.
   - Queries Google Open Buildings 2.5D building heights directly in the cloud.
2. Open STAC / COG Mode (openalbedo.ingestion.stac):
   - Zero-credential open-source fallback for municipal planners, NGOs, and developers.
   - Streams Sentinel-2 Cloud-Optimized GeoTIFFs (COGs) from public AWS / Planetary Computer catalogs.
3. Local High-Performance Engine (PyTorch + NumPy + FastAPI):
   - Handles sub-meter ESRI World Imagery tile streaming (bypassing GEE export restrictions).
   - Runs MobileNetV3 / ResNet-18 material CNN and Cook-Torrance ray tracing (bypassing GEE GPU sandbox limits).
   - Solves CRIMS indoor wet-bulb thermodynamics and serves the real-time 3D browser map.

Benefits:
- Eliminates onboarding barriers for global municipalities without paid Google Cloud accounts.
- Preserves native Google Earth Engine integration to impress Google leadership.
- Protects our heavy deep learning models from cloud sandbox constraints.

================================================================================
6. SPRINT 5 & SPRINT 6: 3D WEBGL EXPLORER & MUNICIPAL BATCH PROCESSOR
================================================================================
Date: November 25, 2026

Pillar 1: 3D GPU Browser Microclimate Explorer (openalbedo/web/)
- Built a high-performance interactive 3D WebGL dashboard using MapLibre GL JS with
  native fill-extrusion 3D building polygons and CartoDB Dark Matter aesthetics.
- Integrated a 50-building empirical testbed centered in downtown Bhubaneswar
  (Master Canteen, Janpath, Capital Hospital, Nayapalli, and Saheed Nagar).
- Implemented 4 dynamic visualization layers:
  1. Optical Albedo (alpha): Inverse-sRGB gamma-linearized reflectance (0.15 to 0.85).
  2. Substrate CNN: 5-class substrate classification (Metal, Concrete, Clay Tile, Green Roof, Cool Membrane).
  3. Wet-Bulb Stress: Modeled indoor wet-bulb temperature (Twb,in) highlighting lethal thresholds (>34.5 C).
  4. Municipal Interventions: Approved elastomeric and polyurethane coatings with living green roof protections
     and deep canyon heat-trapping overrides (SVF < 0.35).
- In-Browser Psychrometric Simulator:
  JavaScript implementation of Arden Buck saturation vapor pressure and Stull wet-bulb equation
  executes in real-time as users adjust Ambient Temperature (30 to 48 C), Direct Solar Irradiance
  (600 to 1200 W/m2), and Target Cool Albedo (0.50 to 0.85) sliders.
- Interactive Inspection Drawer:
  Displays parcel-level baseline vs cooled dry-bulb and wet-bulb temperatures, U-conductance,
  Sky View Factor (SVF), recommended coating technology, and physical rationale.
- Scenario Filter Controls:
  One-click filters for Scenario I (Social Infrastructure: Schools & Hospitals), Scenario II
  (Vulnerable Slums & Shanties), and Scenario III (Commercial & Public Rooftops).

Pillar 2: Scalable Municipal Batch Ingestion Processor (scripts/process_bhubaneswar.py)
- High-throughput CLI pipeline capable of processing 128,421 municipal building footprints.
- Benchmark Performance on 50-building testbed:
  - Throughput: 4,823 buildings per second on CPU.
  - Full Tier 1-4 pipeline evaluated in 0.01 seconds.
  - Automatically handles unprojected WGS84 geographic polygons and metric shapefiles.
- Municipal Portfolio Outputs:
  - Enriched GeoJSON with parcel-level thermal relief and intervention recommendations.
  - Summary JSON with citywide heat relief:
    Scenario I (All compatible roofs): -1.018 C neighborhood cooling.
    Scenario II (Top 10% largest roofs): -0.361 C cooling.
    Scenario III (Top 10% highest wet-bulb stress): -0.361 C cooling targeted to vulnerable shanties.
- Ready for full-city execution on Bhubaneswar Overture Maps / Google Open Buildings datasets.

================================================================================
7. SPRINT 7: GLOBAL PLANETARY EXPANSION (ANY CITY ON EARTH)
================================================================================
Date: November 25, 2026
Strategic Rationale (Co-Founder Review):
Bhubaneswar remains our empirical validation gold-standard testbed (May extreme wet-bulb heatwave + 128,421 footprint scale), while the platform UX and physics are now fully global across all latitudes:

1. Latitude-Aware Geodesic Area Scaling (openalbedo/core/geometry.py):
   - Replaced fixed 20 deg N longitude conversion with dynamic WGS84 ellipsoid degree-to-meter scaling at each polygon centroid latitude: m_per_deg_lon scales by cos(latitude).
   - Ensures roof area and heat flux calculations remain exact from Singapore (1 N) to London/Oslo (51.5 N - 60 N).

2. Per-Building Latitude Solar Geometry (openalbedo/engine/pipeline.py):
   - WGS84 footprints automatically compute local solar zenith cos(theta_z) and solar unit vectors via NOAA SPA equations using the polygon centroid latitude.

3. Live Global OpenStreetMap + Nominatim Ingestion (openalbedo/ingestion/osm.py):
   - Added GlobalOSMClient querying Nominatim geocoder and Overpass building footprints for any bounding box globally without API keys.
   - Exposed /api/v1/explore/geocode and /api/v1/explore/area endpoints in FastAPI.

4. Global 3D Explorer & RH Simulation in Dashboard (openalbedo/web/):
   - Added worldwide city search bar, global climate presets (Phoenix, Cairo, Paris, Jakarta, New Delhi, plus Bhubaneswar validation testbed), and "Analyze Current Map Viewport".
   - Added Ambient Relative Humidity (RHamb) slider (10% to 90%) to contrast arid desert heat against humid wet-bulb crises globally.

================================================================================
8. SPRINT 8: FULL BHUBANESWAR OVERTURE MAPS GEOPARQUET & REPORT (232,140 BUILDINGS)
================================================================================
Date: November 25, 2026

Empirical Execution Results (Overture Maps Release 2026-11-18.0):
- Downloaded 232,140 real building footprints over Bhubaneswar (bbox 85.755, 20.205, 85.895, 20.365)
  via HTTPS Parquet row-group predicate pushdown against Overture Azure Blob mirror (22.86 MB ZSTD GeoParquet).
- Vectorized Tier 1-4 + CRIMS processing completed in 3.30 seconds (70,257.1 buildings/sec).
- Total Roof Area Mapped: 23.274 km2 (143,803 concrete slabs, 88,337 corrugated metal dwellings).
- Heatwave Audit (T_amb = 41.5 C, RH_amb = 55.0%, I_solar = 920 W/m2, cos theta_z = 0.881):
  - Vulnerable Corrugated Metal / Tin Dwellings: mean baseline T_in = 56.85 C, T_wb,in = 36.77 C;
    cool-roof retrofit achieves -10.04 C dry-bulb relief and -2.17 C wet-bulb relief.
  - Scenario I (Universal Adoption across 232,104 safe buildings, 36 canyons gated):
    11.466 km2 effective cool area -> -0.340 C citywide ambient cooling.
  - Scenario II (Top 10% Largest Roofs = 23,184 buildings):
    4.437 km2 effective area -> captures 38.7% of maximum possible citywide cooling (-0.131 C).
  - Scenario III (Top 10% Wet-Bulb Equity = 23,214 vulnerable dwellings):
    Delivers -10.90 C indoor air relief and -2.31 C indoor wet-bulb relief while contributing only -0.013 C
    to outdoor cooling—empirically proving why equity triage is essential for Paper 2.
- Outputs:
  - Enriched GeoParquet: data/bhubaneswar_overture_enriched.parquet
  - Structured JSON & Web Report: data/bhubaneswar_citywide_report.json, reports/BHUBANESWAR_HEAT_RELIEF_REPORT.md, /report
- Brand Identity:
  - Integrated custom Logo1 assets across browser favicon, header wordmark, light/print report cover, and navigation.

================================================================================
9. END-OF-DAY LINE-BY-LINE CTO AUDIT & REPOSITORY HARDENING
================================================================================
Date: November 25, 2026

Bugs Caught & Fixed During Line-by-Line Code Review:
1. WGS84 Degree-vs-Meter Core Erosion Bug (openalbedo/core/geometry.py):
   - erode_building_core previously applied buffer(-1.0) directly in coordinate units. On WGS84
     degree footprints (~0.0002 deg wide), -1.0 eroded by 111 km and collapsed the polygon.
   - Fix: Automatically detects WGS84 degree coordinates via is_wgs84_polygon() and converts
     erosion distance from meters to local degrees scaled by cos(latitude).

2. Shiny Metal Roof Ordering Bug (openalbedo/engine/pipeline.py):
   - Policy screening previously ran BEFORE Cook-Torrance specular glint subtraction. A corrugated
     tin roof with glint-inflated observed_albedo (>= 0.65) falsely triggered "Already Cool"
     and skipped cool-roof coatings.
   - Fix: Moved Cook-Torrance glint subtraction upstream of screen_municipal_intervention(),
     evaluating policy on the glint-corrected surface_albedo.

3. WebGL Canyon Slider Leakage Bug (openalbedo/web/static/js/dashboard.js):
   - Client-side CRIMS slider recalculation previously allowed target cool albedo on deep canyon
     gated buildings (is_canyon_gated). Fixed so canyon-gated parcels maintain baseline albedo
     and update exceedance flags live.

4. Repository Structure & Packaging Hygiene:
   - Moved misplaced batch output files (bhubaneswar_processed.geojson, bhubaneswar_summary.json)
     out of openalbedo/web/static/js/ into data/.
   - Added pyproject.toml, .gitignore, LICENSE (MIT), complete requirements.txt, and top-level
     README.md; exported all new core and ingestion helpers in __init__.py.
   - Verified 38 out of 38 unit tests passing.

================================================================================
10. SPRINT 10: LIVE MULTI-SENSOR RASTER FUSION & SATELLITE BASEMAP UI
================================================================================
Date: November 25, 2026

Implemented Live Pixel Fusion Pipeline (openalbedo/ingestion/fusion.py & basemap.py):
1. Seam-Free Sub-Meter ESRI Patch Stitching (fetch_centered_patch):
   - Computes continuous Web Mercator pixel coordinates (lon_lat_to_pixel_xy) around
     each building's Pole of Inaccessibility at Zoom 19 (~0.30 m GSD), stitches across
     adjacent tile boundaries, and crops an exact 76.8m x 76.8m (256 x 256 px) tensor.
2. Sentinel-2 L2A Cloud-Optimized GeoTIFF (COG) Windowing & CARE Compositor:
   - Added rasterio windowed COG reading across all 6 Bonafoni bands (blue, green, red,
     nir, swir16, swir22) matched via OpenSTACClient with CARE exponential recency decay.
   - Added fast network circuit-breaker so environments blocking S3 COGs fall back
     gracefully in <2 seconds to inverse-sRGB linearized 30 cm ESRI radiometry.
3. Shadow-Harmonized Convolutional Calibration (SH-CC) + Polygon Core Rasterization:
   - Rasterizes the 1.0 m inward-eroded building polygon onto the 256x256 patch grid,
     applies Rayleigh blue-scatter shadow masking, executes circular kernel SH-CC
     (radius = 16 px matching ~10m Sentinel-2 PSF), and feeds both the calibrated surface
     albedo and real 30 cm RGB crop directly into the CNN + CRIMS pipeline.
4. Interactive Satellite Overlay & Calibration Inspector (POST /api/v1/calibrate/building):
   - Added Dark Canvas / ESRI Satellite 30cm toggle pill on the 3D WebGL dashboard
     with translucent thermal extrusions over real rooftops.
   - Added "Calibrate Live from Space" action inside the Building Inspector Drawer
     displaying the live 30 cm satellite crop thumbnail, shadow fraction, and albedo shift.

================================================================================
11. SPRINT 11: REAL 30 CM ROOFTOP DATASET & TRAINED SUBSTRATE CNN BENCHMARK
================================================================================
Date: November 26, 2026

Dataset Harvest (scripts/harvest_rooftop_dataset.py):
- Streamed verified building labels from Overture Maps (2026-11-18.0) across 6 diverse
  global cities: Bhubaneswar, Berlin, Zurich, Munich, Paris, and Phoenix.
- Harvested 450 real 256 x 256 px (76.8m x 76.8m @ 30 cm GSD) ESRI World Imagery patches:
  90 balanced patches per class across all 5 OpenAlbedo substrates.
- Implemented strict spatial-block splitting (longitude quantiles within each city + class):
  355 training patches / 95 held-out validation patches (zero overlapping neighbor leakage).

Transfer Learning & Ablation Results (scripts/train_rooftop_cnn.py):
- Fine-tuned ImageNet-1K pretrained weights with overhead rotation/flip invariants,
  inverse-frequency class weighting, and label smoothing (0.05) across 12 epochs on CPU.
1. MobileNetV3-Small (Production Default — openalbedo/models/weights/mobilenet_v3_small_rooftop.pth):
   - Parameters: 1,522,981 (5.94 MB checkpoint)
   - Spatial Validation Accuracy: 74.74% | Macro-F1: 0.7502
   - Per-Class F1: Concrete 0.875 (Precision 1.000), Cool Membrane 0.842, Clay Tile 0.800,
     Corrugated Metal 0.653, Green Roof 0.581 (most Green errors come from partial sedum on
     large European industrial metal warehouses within 76.8m context windows).
   - CPU Latency: 14.95 ms per building.
2. ResNet-18 (Ablation Reference):
   - Best Spatial Validation Accuracy: 68.4% | Macro-F1: 0.675 | CPU Latency: 38.09 ms/building.
   - Finding: Lightweight MobileNetV3-Small outperforms heavier ResNet-18 (+6.3% acc, 2.5x faster)
     due to stronger inductive regularization under small-to-medium sub-meter urban datasets.

Production Integration:
- RooftopMaterialPredictor and create_material_classifier auto-load trained weights on startup.
- Updated dashboard.js "Calibrate Live from Space" to run live CNN inference on retrieved 30 cm crops.

================================================================================
12. SPRINT 12: VISUAL DASHBOARD FIXES, OVERTURE GLOBAL STREAMING & BYO-GEE MODAL
================================================================================
Date: November 26, 2026

Visual & Reliability Fixes Applied From User Screenshot Inspection:
1. Eliminated "API KEY REQUIRED" CartoDB Watermark Tiles:
   - Replaced basemaps.cartocdn.com with watermark-free ESRI World Dark Gray Canvas
     (World_Dark_Gray_Base + World_Dark_Gray_Reference) plus ESRI 30 cm Satellite.
2. Instant Dense 3D Real Buildings on Launch:
   - Replaced 50 scattered tiny synthetic boxes with instant (<150 ms) spatial queries
     against our local 232,140-building Bhubaneswar Overture GeoParquet centered on
     dense downtown Janpath/Unit-9 (85.8315 E, 20.2895 N, Zoom 16.4, pitch 58).
3. Eliminated Overpass API Timeouts on Global Cities (Paris Fix):
   - Added fetch_remote_overture_footprints() in overture.py streaming directly from
     Overture Maps Azure Blob GeoParquet as primary source for Global City Explorer.
4. Zero-Credential "Bring-Your-Own-GEE" Script Exporter:
   - Preserved 100% free worldwide access without exposing founder GEE quotas.
   - Added GET /api/v1/gee/script and interactive "GEE Script" modal inside dashboard
     generating viewport-synced JavaScript and Python Sentinel-2 Cloud Score Plus scripts.

================================================================================
13. SPRINT 13: OPENFREEMAP GLOBAL VECTOR TILES & ZERO-WAIT ANY-TOWN ENGINE
================================================================================
Date: November 26, 2026

Architecture Upgrade (100% Free Global Coverage, Zero Black Transitions, Every Small Town/Village):
1. Switched WebGL 3D Basemap to OpenFreeMap Liberty Global Vector Style:
   - Replaced zoom-capped raster ESRI Dark Gray Canvas (maxzoom 16, black voids during
     pan/zoom) with https://tiles.openfreemap.org/styles/liberty (HTTP 200, ACAO *).
   - Provides smooth 60 FPS global country/city/town/village vector tiles across Zoom 0-22,
     readable locality labels, and built-in building/building-3d footprints worldwide.
   - Positioned optional Satellite 30cm raster overlay right below vector symbol layers so
     street and village names remain crisp even over aerial imagery.

2. Instant Global Vector-Batch Engine (POST /api/v1/explore/vector-batch):
   - Extracts visible OpenFreeMap vector building polygons (map.queryRenderedFeatures on
     building-3d and building layers) on pan/zoom stop (moveend debounced at zoom >= 14),
     evaluates them server-side through Tier 1-4 + CRIMS in < 0.3 seconds, and colors
     rooftops worldwide with zero Overpass API timeouts.
   - Retains 130 ms local GeoParquet streaming inside Bhubaneswar bbox (232,140 buildings)
     and automatic Overture/Overpass fallback if vector tiles are sparse in remote areas.

================================================================================
14. SPRINT 14: PRODUCTION LIVE SENTINEL-2 + UNIVERSAL CLICK-ANY-HOME PRECISION
================================================================================
Date: November 26, 2026

Production Upgrades Engineered from End-User / Founder Inspection:
1. Live Viewport-Wide & Parallel Sentinel-2 L2A Engine (openalbedo/ingestion/fusion.py):
   - Replaced serial 30-request COG reads with 6-thread parallel rasterio window fetching
     plus thread-safe scene & window caching (_S2_WINDOW_CACHE, _STAC_SEARCH_CACHE),
     cutting single-building space calibration from ~77.5s down to ~3-4s (<50 ms cached).
   - Added sample_viewport_sentinel2_albedo() for single-pass live Sentinel-2 Bonafoni
     albedo sampling across every building in /explore/area and /explore/vector-batch.
   - Parallelized 30 cm ESRI World Imagery tile stitching in basemap.py.

2. Center-Outward Spatial Sorting in Bhubaneswar Overture Parquet (overture.py):
   - Replaced blind Parquet slice ordering (which left the center of viewport uncolored)
     with exact Euclidean distance sorting to viewport center and 1,200 building capacity.

3. Cascading Fuzzy Address Search, Live Autocomplete, Live Weather & Universal Home Pin:
   - Added Photon fuzzy OSM autocomplete (/api/v1/explore/suggest) + progressive clause
     trimming in osm.py so complex multi-part queries (e.g. 'ITER SOA University, Jagamara,
     Bhubaneswar') resolve cleanly.
   - Added live Open-Meteo meteorological syncing (/api/v1/explore/weather).
   - Upgraded Satellite 30cm mode to translucent 0.44 overlay under street/house labels so
     individual roof tanks/tin/concrete details stay razor clear, and added automatic live
     30cm + Sentinel-2 calibration on click for ANY mapped OR unmapped house on Earth.

================================================================================
15. SPRINT 15: ZERO-FLASH PLANETARY TILE PYRAMID & GLOBAL NASA THERMAL ATLAS
================================================================================
Date: November 26, 2026

Root-Cause Fix for Black/White Zoom Transitions & Empty Zoomed-Out World View:
1. Continuous Zero-Flash Multi-Scale Tile Pyramid (dashboard.js + style.css):
   - Eliminated OpenFreeMap Liberty's white #f8f4f0 background flash and black voids
     by locking #0c1a30 ocean navy canvas, fadeDuration: 0, maxTileCacheSize: 900,
     tightened flight curves (curve: 0.65, maxDuration: 1100ms), and stacking:
       Layer 1 (z0-z22 permanent floor): NASA BlueMarble_NextGeneration
       Layer 2 (Street Map floor): OpenStreetMap global raster tiles underneath vectors
       Layer 3 (Satellite Mosaic z0-z22): EOX Sentinel-2 Cloudless 2023 (10m Earth)
       Layer 4 (Planetary Thermal z0-z11): NASA GIBS MODIS_Terra_Land_Surface_Temp_Day
       Layer 5 (Sub-Meter Homes z8-z22): ESRI World Imagery 30cm below street/town labels

2. Global Urban Heat & Albedo Atlas Across All 6 Continents (Zoom 0-13.8):
   - Added 36 clickable global city heat nodes (South Asia, SE Asia, Middle East, Africa,
     Europe, Americas, East Asia, Oceania) paired with NASA MODIS thermal shading so
     the entire world visualizes Earth's urban heat & albedo opportunity from space down
     to individual homes cleanly.

================================================================================
16. SPRINT 16: GOOGLE EARTH 3D GLOBE PROJECTION & ITER SOA GEOCODING PRECISION
================================================================================
Date: November 26, 2026

1. True 3D Spherical Earth Projection (MapLibre GL JS v5.1.0):
   - Upgraded MapLibre GL JS from 3.6.2 -> 5.1.0 with native { type: "globe" } projection
     and atmospheric space horizon (setSky), replacing flat Mercator pan-out with real
     Google-Earth orbit flights (flyGoogleEarth: curve 1.55, zooms smoothly into orbit to
     reveal the whole round Earth and swoops down onto the destination street).
   - Replaced muddy/cluttered vector overlaps in Satellite mode by cleanly hiding Liberty's
     intermediate landcover/bridge layers while preserving sharp borders & text labels on top
     of high-contrast ESRI 30cm + EOX 10m Sentinel-2 imagery.

2. Location-Biased Fuzzy Geocoding & Landmark Priority (osm.py + app.py):
   - Added viewport lat/lon bias propagation into Photon (/api/v1/explore/suggest and
     /api/v1/explore/geocode) and prioritized landmark-preserving fallbacks ahead of broad
     locality strings so queries like "ITER SOA" or "Iter Soa University, Jagamara,
     Bhubaneswar" resolve directly to ITER campus instead of generic neighborhood roads.

================================================================================
17. SPRINT 17: INSIDE-BUILDING THERMAL TWIN, SUN/SHADOW SIMULATOR & STREET/DRONE HOOKS
================================================================================
Date: November 26, 2026

Implemented All 3 Experiential Digital-Twin Features Inside OpenAlbedo Dashboard:
1. Interactive Thermal X-Ray Cutaway Twin (index.html + style.css + dashboard.js):
   - Live SVG cross-section inside Building Inspector showing solar rays entering at
     active solar hour, reflected fraction proportional to surface albedo, heat flux
     across roof slab into top-floor rooms, indoor dry/wet-bulb readout, and 1-click
     "Current Roof" vs "Cool Coated" comparison toggle.

2. Time-of-Day Sun & 3D Shadow Simulator (06:00 -> 19:00):
   - Added solar_hour parameter in schemas.py / app.py plus interactive dashboard slider
     and "Play Day" animator driving MapLibre directional map.setLight() shading and
     diurnal indoor CRIMS temperature curves across every hour of daylight.

3. Free Open Street Context & 5 cm Campus / Drone Orthophoto Overlay:
   - Added /api/v1/explore/streetview querying Panoramax & Wikimedia Commons Geosearch
     (100% free, zero API key) to show ground-level context alongside 30cm aerial crops.
   - Added client-side Geo-Anchored 5cm Campus / Drone Photo Uploader layering custom
     high-res PNG/JPG drone imagery directly onto the live MapLibre 3D viewport.

================================================================================
18. SPRINT 18: 3-STAGE ORBITAL GLOBE FLIGHT, NO-CACHE ASSETS & ROURKELA OVERTURE
================================================================================
Date: November 26, 2026

1. Signature 3-Stage Orbital Flight Engine (dashboard.js):
   - Replaced flat short hops with choreographed Ascent-to-Orbit -> 3D Globe Rotation ->
     Tilted Dive-to-Roof flight (flyGoogleEarth), pausing mid-flight API calls cleanly
     until destination touchdown so animations stay smooth at 60 FPS.

2. Global Overture Azure Caching + Queryable Satellite Building Extraction:
   - Verified Rourkela Chhend Colony streams 104 Overture buildings where OSM lacked maps.
   - Added center-prioritized distance sorting + spatial region caching in overture.py
     and kept building/building-3d layers queryable at 0 opacity in Satellite Hybrid mode.
   - Added Cache-Control: no-store on /dashboard plus ?v=18 query versioning on CSS/JS
     so browsers immediately pick up MapLibre v5.1.0 + updated UI without stale cache.

================================================================================
19. SPRINT 19: PERSISTENT SELF-GROWING WORLD TILE ENGINE (GLOBAL MAP FUSION)
================================================================================
Date: November 26, 2026

Implemented Persistent Global World Tile Store (openalbedo/ingestion/overture.py + app.py):
- Added get_or_build_world_tile_footprints() tiling the globe into 0.04 deg x 0.04 deg
  (~4.4 km x 4.4 km) persistent GeoParquet cells inside data/world_tiles/, unifying
  Overture Maps (Google Open Buildings + Microsoft Buildings + OpenStreetMap combined).
- Added 512 KB Parquet tail footer buffering inside _HTTPSeekableFile to cut remote HTTP
  Range handshakes dramatically.
- First visit to any town/city worldwide hydrates its unified tile permanently (~1-3 MB);
  every subsequent pan, zoom, and reload streams up to 1,200 center-sorted buildings
  in <80 ms identical to Bhubaneswar, fixing missing OSM polygons in towns like Chhend,
  Rourkela.

================================================================================
20. SPRINT 20: FEDERATED ULTRA-HD NATIONAL ORTHOPHOTOS & ZERO-COST SOVEREIGN BUILDER
================================================================================
Date: November 26, 2026

Zero-Cost Sovereign Engineering ($0/month, Laptop-Safe):
1. Federated Country-by-Country Open National Orthophotos (dashboard.js):
   - Verified live HTTP 200 (ACAO: *) and bounded cleanly by national bboxes on top of
     ESRI 30 cm:
       - USA: USGS National Map USGSImageryOnly (z13-19)
       - France: IGN BD ORTHO 20 cm (z13-20)
       - Netherlands: PDOK Luchtfoto 8 cm (z13-20)
       - Switzerland: swisstopo SWISSIMAGE 10 cm (z13-20)

2. Laptop-Safe LRU Cache Guard & Priority City Pre-Warmer (overture.py + scripts/):
   - Enforced 250 MB LRU disk bound (enforce_world_tile_cache_limit) in data/world_tiles/.
   - Added scripts/prewarm_cities.py and infrastructure/sovereign_tiles/build_sovereign_map.py
     so developers can pre-warm unified city tiles or compile standalone Geofabrik +
     Planetiler .pmtiles archives completely free on local hardware.

================================================================================
21. SPRINT 21: 5-SOURCE FREE GLOBAL SEARCH CASCADE (WIKIPEDIA + OPEN-METEO)
================================================================================
Date: November 27, 2026

Added Open-Meteo Global Gazetteer + Wikipedia Geosearch fallbacks inside GlobalOSMClient
(openalbedo/ingestion/osm.py) alongside Nominatim, location-biased Photon, and token-relevance
trimming—ensuring virtually every village, district, campus, and landmark on Earth resolves
free of cost with zero paid Google/Swiggy APIs.

================================================================================
22. SPRINT 22: ARCGIS WORLD GEOCODER (HERE/TOMTOM GLOBAL POI & COLONY DIRECTORY)
================================================================================
Date: November 27, 2026

Integrated zero-key ArcGIS World Geocoding (`findAddressCandidates`) into GlobalOSMClient
(openalbedo/ingestion/osm.py) for both `geocode_city` and `autocomplete_places`, resolving
previously unmapped Indian schools, colonies, and apartments such as
`deepika english medium school,rourkela` -> Sector-5 Rourkela (22.25097, 84.86650).

================================================================================
23. SPRINT 23: ENGINE A — OPENALBEDO COMMUNITY EVOLVING MAP STORE
================================================================================
Date: November 27, 2026

Implemented Engine A (openalbedo/ingestion/community.py + app.py + dashboard.js):
- Added SQLite-backed CommunityMapStore (`data/openalbedo_community.db`) with REST API
  endpoints `GET /api/v1/community/places` and `POST /api/v1/community/places`.
- Wired "+ Pin New Store / Locality" interactive map dropper + modal so anyone can add
  new stores, schools, colonies, or cool roofs directly onto the live map.
- Community-mapped entries immediately rank #1 in both `/api/v1/explore/suggest` and
  `/api/v1/explore/geocode` ahead of external providers.

================================================================================
24. SPRINT 24: PHASE 1 SOVEREIGN MAP ENGINE (GEONAMES FTS5 + HTTP 206 PMTILES)
================================================================================
Date: November 27, 2026

Phase 1 Self-Hosted World Map Infrastructure Built ($0 Cost):
1. Self-Hosted GeoNames SQLite FTS5 Search Engine (openalbedo/ingestion/geonames.py):
   - Streams official GeoNames country/global dumps into SQLite FTS5 (`data/openalbedo_geonames.db`)
     for <10 ms local search of towns, villages, colonies, and landmarks.
   - Wired into /api/v1/explore/suggest & /api/v1/explore/geocode right after CommunityMapStore.

2. Native HTTP 206 Partial Content PMTiles Range Server (openalbedo/api/app.py):
   - Added GET/HEAD /tiles/{archive_name}.pmtiles serving self-hosted .pmtiles archives
     cleanly with byte-range slicing (`206 Partial Content`), plus /api/v1/map/sovereign-status.
   - Registered `pmtiles@3.2.0` Protocol inside dashboard.js / index.html.

================================================================================
25. SPRINT 25: CLOUD-ONLY MODE + GITHUB ACTIONS AUTO-EXPANDING WORLD MAP
================================================================================
Date: November 27, 2026

Implemented Zero-Laptop-Storage Cloud Automation ($0/month):
- Added OPENALBEDO_CLOUD_ONLY=true support in overture.py and OPENALBEDO_REMOTE_PMTILES_URL
  streaming inside app.py / dashboard.js so OpenAlbedo can run with 0 MB local tile disk.
- Built scripts/cloud_publish_hf.py + .github/workflows/expand_world_map.yml (runs weekly
  and on-demand in GitHub Actions to compile Geofabrik -> Planetiler .pmtiles and global
  GeoNames 12M FTS5 index, publishing straight to Hugging Face Datasets for $0).


================================================================================
2026-11-29 PRODUCTION & DEPLOYMENT HARDENING LOG
================================================================================
- Hugging Face Organization & Dataset: Transferred world map dataset to `openalbedo/openalbedo-world-map` with dual-author GitHub Actions token routing (`HF_TOKEN` / `HF_TOKEN_ANKITA`) and Geofabrik mirror fallback hardening.
- Production Container & Dataset Card: Added `Dockerfile` (GDAL + Uvicorn on port 8050 + `/health` check) and a Hugging Face dataset card (now generated by `scripts/hf_dataset_card.py`).
- Security & Reliability Hardening:
  - Added sliding-window IP rate limiter (`_RATE_LIMIT_MAX_BUCKETS = 10000`, `30 req/60s`) on heavy POST endpoints in `openalbedo/api/app.py`.
  - Fixed SQLite connection lifecycle in `CommunityMapStore._connect` (`try ... finally: conn.close()`) and verified `GeoNamesStore` connection closing.
- Machine Learning Pipeline Fortification:
  - Checkpoint loading: Sanitized state dictionary keys in `create_material_classifier` to automatically strip `module.` DataParallel prefixes.
  - Optical normalization: Enforced `np.nan_to_num` on Z-score standardized patch tensors to prevent NaN/Inf input propagation into PyTorch backbones.
  - Device placement: Dynamic model parameter device extraction (`next(model.parameters()).device`) in `RooftopMaterialPredictor.predict`.
  - Data augmentation: Replaced PIL geometric rotation with lossless orthogonal transpositions (`Image.Transpose.ROTATE_90/180/270`) in `RooftopPatchDataset`.
- Cool-Roof ROI Endpoint: Added `POST /api/v1/roi/building` returning before/after albedo, indoor dry-bulb/wet-bulb relief, annual kWh saved, and SVF canyon gate status.
- Verification: `pytest -v` passing 59/59 tests cleanly.

================================================================================
2026-12-04 — Roof material was a guess; Landsat says Old Town is a concrete town
================================================================================
- Found: footprints under ~42 m2 with no height were labelled "Slum/Informal" with a metal
  roof (88,337 of 232,140 buildings in Bhubaneswar). Fixed in ingestion/overture.py and
  ingestion/osm.py: "informal" only from explicit map tags; material "assumed concrete"
  unless tagged; the products show "(assumed)".
- Landsat check re-run (scripts/check_against_landsat.py), day-and-night model:
  Old Town RMSE 1.74 -> 1.27 C, bias +1.11 -> +0.34 C. Delhi 1.40 -> 1.43 C, bias now -0.74 C
  (real metal roofs missed). Phoenix 3.62 -> 2.28 C. Old results kept in data/validation/archive/.
- New experiment: scripts/estimate_metal_share.py (thermal unmixing per 90 m block,
  out-of-sample across passes). Metal about 6% of roof area. Block shares do not transfer
  across weeks (1.63 vs 1.50 C), though two passes a day apart agree (0.35 C). Not usable
  as a material map. Details: RESEARCH_PROGRAMME.md, project 15.
- Citywide run re-done: mean 2 pm design-day room temperature 52.6 -> 49.3 C.


================================================================================
2026-12-05 — Rooms checked against field loggers; the room model in closed form
================================================================================
- Found: Explorer and Deep Explorer used two different room models, and both ran far too
  hot (tin rooms at 63 C on a 38 C day). Replaced with one four-node model in
  core/heat_dose.py (roof outer, roof inner, room air, room mass; ceiling radiates to the
  room through its own emissivity; operative temperature reported).
- Field check (scripts/check_against_field_loggers.py): Ahmedabad slum homes, October 2017,
  four roof types with indoor loggers (Vellingiri et al. 2020,
  https://doi.org/10.4103/ijoem.IJOEM_120_19), driven by ERA5 for the same days.
  RMSE 1.02 C, bias +0.66 C. Landsat roof check still holds (Old Town RMSE 1.29 C).
- The citywide numbers above ("49.3 C") came from the old model and must be rebuilt.
- New: core/periodic.py. For a heatwave that repeats day after day, the four-node network is
  solved per daily harmonic, (i w C + G) T = f, instead of stepped every 5 minutes.
  Result: room(t) = P(t) + (1 - albedo) Q(t), with P and Q set by the weather and roof type
  only. Peak room temperature is convex in albedo; its slope at the hottest moment is the
  cool-roof sensitivity S.
  - Agrees with the step model within 0.11 C RMSE across all roof types, bare and coated
    (tests/test_periodic.py).
  - 1,000,000 buildings in 2.4 s; the step model takes 16 s for 2,000.
  - S at albedo 0.25, 41.5 C dry heat: concrete 9.7, clay tile 10.0, fibre cement 8.8,
    bare tin 6.9 C per unit albedo. Rule of thumb: about 1 C cooler room at its hottest
    for every +0.1 of roof albedo on a concrete roof. Similar in humid heat (36.7 C).
  - This is the admittance idea from building physics applied to every roof at once; it is
    not new physics. What is new for us is planet-scale rooms from one solve per roof type.
- Still open: indoor moisture gains (wet-bulb is a lower bound), street width fixed at
  11.5 m, roof type assumed concrete unless tagged.


================================================================================
2026-12-05 — The open items closed; search and analysis made faster
================================================================================
- Indoor moisture: 0.32 kg per m² of floor a day (8 kg a day for four people in 25 m²,
  BS 5250), added to room vapour as G / (air mass flow). Adds 0.2-0.5 C of indoor
  wet-bulb, most in closed concrete rooms.
- Street width: measured per building as the median wall-to-wall gap to its 3 nearest
  footprints within 60 m (core/geometry.measure_street_gaps). Central Bhubaneswar median
  4.2 m, not the 11.5 m we assumed. 2,000 buildings in 0.7 s.
- Roof type: an accepted contributor roof report now overrides the assumed concrete.
  The city rebuild also runs every roof as metal sheet to show the range.
- City rebuilt with the logger-checked room model through Bhubaneswar's hottest recorded
  heatwave (ERA5, 3 days from 2024-05-28, peak 37.9 C at 57 %):
  mean room peak 40.5 C, coated 35.9 C, night low 32.2 C, 0 rooms above 32 C indoor
  wet-bulb. If every roof were metal sheet: 40.1 C (thin roofs also lose heat faster).
  The old "49.3 C" came from a fixed 41.5 C / 55 % afternoon with outdoor wet-bulb
  32.75 C, beyond the city's record. Old report kept in data/validation/archive/.
  The rebuild reused stored sky view; street gaps apply to new analyses only.
- Cost: heat kept out dq = U·dα·G/(h_out + h_rad + U) on the place's own days at or
  above 30 C; electricity only if the home runs AC (COP 3, 8 h a day). About 12-18 kWh
  per m² a year in Bhubaneswar, in the range field studies report. For homes without AC
  the figure is the coating cost per degree of room cooling.
- Speed:
  - Wet-bulb from a 2D table (error < 0.02 C, exact solve outside it): stepped room
    model about 10 times faster.
  - Building table and bounds cached: lookup 3.5 s -> 0.03 s.
  - Sentinel-2 anchors per 0.02 deg cell, kept 3 days, neighbours warmed in the background;
    scripts/warm_city_anchors.py prepares a whole city (Bhubaneswar: 182 cells, 20 min).
  - ERA5 kept on disk 30 days; downloads shared between requests.
  - Analysis of a view in a prepared cell: about 8 s; the same view again: 0.14 s.
  - The closed form (periodic.simulate_fast) agrees on room air within 0.27 C over a real
    spell but drifts about 2.5 C on roof surface peaks; kept for planet-scale runs only.
- Search: answers from our own data first (contributors, GeoNames, and a new Overture
  places index in SQLite full-text, 109k places for Odisha in 25 MB). OpenStreetMap
  (Photon) is asked only when no local name is exactly what was typed. When nothing has
  every word, words are dropped from the end and the reply says so. Ranking prefers names
  with fewer extra words ("Lord Lingaraj Temple" over "Lingaraj Temple Road railway
  station"). Local answers in 10-20 ms.
- Checked: "ITER C Block" is in neither OpenStreetMap nor Overture. The search box now
  offers to add a missing place to our map.
