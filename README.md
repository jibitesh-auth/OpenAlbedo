# OpenAlbedo

<p align="center">
  <img src="openalbedo/web/static/img/logo-tagline-light.png" alt="OpenAlbedo — Building Intelligence for Cooler Cities" width="540">
</p>

**OpenAlbedo** is an open-source, planetary-scale Urban Reflection Explorer and Space-to-Indoor Microclimate Simulator founded by **Ankita Singh** and **Jibitesh Kumar Mishra** (with AI Co-Founder Antigravity).

It replaces expensive commercial high-resolution satellite tasking ($20-$35+/km2) with open Earth observation (`ESRI World Imagery` + `Copernicus Sentinel-2 L2A` + `Overture Maps GeoParquet`), eliminates false cool-roof signals from midday metallic sun glint, gates urban street canyons to prevent pedestrian heat entrapment, and models indoor human wet-bulb survivability via **CRIMS (Coupled Rooftop-to-Indoor Microclimate Simulator)**.

---

## Core Scientific Breakthroughs

1. **Radiometric Democratization & CARE (`openalbedo/core/radiometry.py`)**
   - Inverse-sRGB linearization (`(DN / 255)^2.2`) + ITU-R BT.601 spatial luminance decoupling paired with Bonafoni & Sekertekin (2020) Sentinel-2 broadband albedo truth.
   - **SH-CC**: Rayleigh diffuse blue-scatter cast shadow masking (`(Blue - Red)/(Blue + Red + eps)`).
   - **CARE**: Causal historical exponential recency decay (`exp(-0.05 * delta_t)`), eliminating 50-day future-look latency.
2. **3-Tier Zero-DSM Urban Geometry & Canyon Gating (`openalbedo/core/geometry.py`)**
   - **Tier 1**: Inward morphological core erosion (`1.0 m`, automatically scaled from meters to local degrees on WGS84 footprints).
   - **Tier 2**: Sky View Factor canyon safety gate (`SVF = cos(arctan(2*H/W))`) blocking diffuse white coatings where `SVF < 0.35` to prevent street-level radiative trapping.
   - **Tier 3**: Analytical Lambertian slope normalization + latitude-exact WGS84 geodesic area scaling globally.
3. **Sub-Meter Texture CNN & Specular Glint Inversion (`openalbedo/models/`, `openalbedo/core/glint.py`)**
   - 5-class rooftop substrate classifier (`MobileNetV3-Small` and `ResNet-18`) centered on each building's Pole of Inaccessibility (`76.8m x 76.8m` at `30 cm` GSD).
   - **Cook-Torrance Microfacet BRDF** removes solar specular glint from corrugated galvanized metal roofs *before* policy screening, eliminating the "Shiny Metal Roof Illusion."
4. **CRIMS Space-to-Indoor Thermodynamics (`openalbedo/core/crims.py`)**
   - Translates orbital albedo into indoor dry-bulb temperature (`T_in`) via the dimensionless **Mishra-Singh Number (`Pi_MS`)**.
   - Solves indoor relative humidity suppression via **Arden Buck** saturation vapor pressure and computes physiological **Indoor Wet-Bulb Temperature (`T_wb,in`)** via Stull (2011).

---

## Full-City Empirical Benchmark: Bhubaneswar (232,140 Buildings)

Run directly against Overture Maps GeoParquet Release `2026-11-18.0` (`85.755, 20.205, 85.895, 20.365`) under a May peak heatwave (`41.5 C`, `55% RH`, `920 W/m2`):

- **Throughput**: `232,140` building footprints simulated in `3.30 seconds` (`70,257.1 buildings/sec`).
- **Vulnerable Tin / Corrugated Metal Dwellings (`88,337` homes)**:
  - Baseline indoor air peak: `56.85 C` (`T_wb,in = 36.77 C`).
  - Cool-roof retrofit relief: `-10.04 C` dry-bulb, `-2.17 C` wet-bulb.
- **Scenario I (Universal Safe Rollout)**: `232,104` retrofitted (`36` canyons safely gated) -> `11.466 km2` effective cool area -> `-0.340 C` citywide air cooling.
- **Scenario II (Top 10% Largest Roofs)**: `23,184` buildings capture `38.7%` of maximum possible outdoor citywide cooling.
- **Scenario III (Top 10% Wet-Bulb Equity)**: `23,214` vulnerable dwellings receive `-10.90 C` indoor dry-bulb relief and `-2.31 C` wet-bulb relief despite contributing only `-0.013 C` outdoors.

See full details in [reports/BHUBANESWAR_HEAT_RELIEF_REPORT.md](reports/BHUBANESWAR_HEAT_RELIEF_REPORT.md).

---

## Repository Architecture

```text
openalbedo/
├── core/        # CRIMS thermodynamics, CARE radiometry, Cook-Torrance glint, SVF geometry
├── models/      # PIA patch extraction, MobileNetV3 / ResNet-18 substrate classifiers
├── engine/      # Policy compatibility router & unified Tier 1-4 evaluation pipeline
├── ingestion/   # Dual-Engine GEE, Open STAC, ESRI World Imagery, Live Global OSM, Overture GeoParquet
├── api/         # Production FastAPI REST service & schemas
└── web/         # 3D WebGL MapLibre Explorer (/dashboard) & Citywide Heat Relief Report (/report)
scripts/         # Citywide Overture ingestion & municipal batch runners
tests/           # 38-test automated verification suite (pytest)
reports/         # Generated citywide climate impact reports
research_notes/  # Founding research log, tech stack & multi-paper publication roadmap
```

---

## Quickstart

### 1. Install Dependencies
```bash
pip install -r requirements.txt
pip install -e .
```

### 2. Run Automated Verification
```bash
python -m pytest -v tests/
```

### 3. Launch the 3D Global Microclimate Explorer & API
```bash
python -m uvicorn openalbedo.api.app:app --host 127.0.0.1 --port 8050
```
Open in your browser:
- **3D Global Explorer**: `http://127.0.0.1:8050/dashboard`
- **Bhubaneswar Citywide Report**: `http://127.0.0.1:8050/report`
- **Swagger REST API Docs**: `http://127.0.0.1:8050/docs`

### 4. Re-Run Full Overture Maps Citywide Ingestion
```bash
python -u scripts/ingest_overture_bhubaneswar.py
```

---

## Authors & License

Created by **Ankita Singh**, **Jibitesh Kumar Mishra**, and **Antigravity (AI Co-Founder)**.
Released under the [MIT License](LICENSE).
