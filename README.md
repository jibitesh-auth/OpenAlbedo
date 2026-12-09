# OpenAlbedo


**OpenAlbedo** shows how a roof shapes the heat around it, for any building on Earth, free.
It was founded by **Ankita Singh** and **Jibitesh Kumar Mishra**.

- **Inside the roof**: how hot the room below gets on a hot afternoon, and its wet-bulb temperature.
- **Outside the roof**: how hot the roof surface gets, how much heat it gives to the street air, and
  whether a bright roof would glare into taller neighbours.
- **OpenAlbedo Maps**: a free map of the whole world with satellite view, search and an open API.
  The map files are on [Hugging Face](https://huggingface.co/datasets/openalbedo/openalbedo-world-map).
- **Contributions**: people fix the map and correct roofs, and earn points and credit for it.

Everything is built from free and open data (Sentinel-2, Overture Maps, OpenStreetMap, GeoNames, Esri World
Imagery for display) and costs nothing to use or to run.

---

## How the model works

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
4. **Outside the roof (`openalbedo/core/outdoor.py`)**
   - Roof surface temperature from the sol-air balance, `T_s = T_air + (1 - albedo) I cos(z) / h_eff`.
   - Heat given to the street air, `H = h_conv (T_s - T_air)`, reported in kW per building and summed per area.
5. **CRIMS Space-to-Indoor Thermodynamics (`openalbedo/core/crims.py`)**
   - Translates orbital albedo into indoor dry-bulb temperature (`T_in`) via the dimensionless **Mishra-Singh Number (`Pi_MS`)**.
   - Solves indoor relative humidity suppression via **Arden Buck** saturation vapor pressure and computes physiological **Indoor Wet-Bulb Temperature (`T_wb,in`)** exactly from the psychrometric equation (ASHRAE Fundamentals ch. 1; Stull 2011 is used only as the solver's starting value).
   - Screens coatings and sets roof longwave loss with the **roof** sky view factor, from neighbouring building heights (see `research_notes/EQUATION_REVIEW.md`).

---

## Full-City Empirical Benchmark: Bhubaneswar (232,140 Buildings)

Run against Overture Maps GeoParquet Release `2026-11-18.0` (`85.755, 20.205, 85.895, 20.365`), through the city's hottest recorded heatwave (3 days from 2024-05-28, peak `37.9 C` at `57% RH`, ERA5):

- **Rooms**: every top-floor room run hour by hour with the room model checked against indoor loggers. Mean peak `40.54 C` (range `38.5`-`43.1 C`), night low `32.24 C`.
- **Cool roofs**: mean room peak falls to `35.94 C` (`-4.6 C`, range `-2.8` to `-5.4 C`), wet-bulb `-0.34 C`; heat dose over the spell falls from `36.22` to `27.83` million C-hours.
- **Roof type**: concrete unless mapped or reported by a contributor; if every roof were metal sheet the mean peak would be `40.06 C`.
- **Scenario I (Universal Safe Rollout)**: `232,136` retrofitted -> `0.338 C` citywide air cooling (range `0.11`-`0.35 C`; about `0.2 C` once coatings age).
- **Scenario III (Top 10% Wet-Bulb Equity)**: `23,214` homes, `-4.72 C` room relief.

All values are modeled, not measured. Ranges are the 5th-95th percentile of 150 runs with every uncertain input varied (`scripts/city_uncertainty.py`); against measured rooms the model is within `1.0 C` RMSE. Figures were revised in December 2026 after the equation review; earlier versions used Stull (2011) wet-bulb and the street-level sky view factor.

See full details in [reports/BHUBANESWAR_HEAT_RELIEF_REPORT.md](reports/BHUBANESWAR_HEAT_RELIEF_REPORT.md).

---

## Repository layout

```text
openalbedo/
├── core/        # physics: indoor model (CRIMS), outdoor roof heat, radiometry, glint, geometry
├── models/      # roof-type classifiers
├── engine/      # area pipeline, coating policy, world map index, exports
├── ingestion/   # Sentinel-2 (STAC), Overture, OpenStreetMap, Esri imagery, GeoNames
├── learning/    # non-personal training signals, map and roof reports, contributor points
├── api/         # FastAPI app and routers
└── web/         # pages, styles and scripts
scripts/         # city runs, training export, Hugging Face dataset card
tests/           # pytest suite
research_notes/  # ENGINEERING.md (read first), RESEARCH_PROGRAMME.md, equation review, research log
```

> **Free for everyone, for good.** OpenAlbedo has no paid plans and never will. The code is MIT licensed, the city results are open data (ODbL), every input is open or free to read, and you can run your own copy with no API keys or paid services.

---

## Free and open

| What | Licence | Where |
|---|---|---|
| Code | MIT | this repository |
| Bhubaneswar results (232,140 buildings) | ODbL 1.0 | `/open-data` on any running copy: CSV, Parquet, JSON |
| Building outlines | ODbL (© OpenStreetMap contributors, Overture Maps Foundation) | fetched on demand |
| Sentinel-2 L2A | Copernicus open licence | Microsoft Planetary Computer / AWS Earth Search |
| Esri World Imagery | Esri terms | read on demand during an analysis; only per-building numbers are kept, imagery is never redistributed |

### How roof reflectance is measured

When you analyse an area, every roof is read from 30 cm imagery calibrated against Sentinel-2 (Shadow-Harmonised Convolutional Calibration):

1. Esri tiles are linearised from sRGB. This is relative brightness, not albedo.
2. A Sentinel-2 anchor is built at its native 10 m from up to three recent low-cloud passes, weighted by recency (CARE, w = exp(-0.05 dt)), as Bonafoni-Sekertekin broadband albedo.
3. Inside each 10 m circular kernel the lit part of the fine image is scaled to the Sentinel-2 mean; Rayleigh shadow pixels ((B-R)/(B+R) > 0.15) are left out.
4. A roof's value is the median of lit, calibrated pixels in its footprint eroded by 1 m (0.5 m under 40 m², none under 15 m²).

Each roof gets a confidence score (high / medium / low) from its data source, clean pixel count, shadow share, how even it is, and whether its height is mapped. Without Sentinel-2 the roof keeps a typical value for its material and is marked low confidence. Code: `openalbedo/engine/batch_calibration.py`.

---

## Run your own copy

With Docker:
```bash
git clone https://github.com/jibitesh-auth/OpenAlbedo.git
cd OpenAlbedo
docker build -t openalbedo .
docker run -p 8050:8050 -v openalbedo-data:/app/data openalbedo
```
Then open `http://localhost:8050`. Settings are in `.env.example`; none are required.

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

### 3. Run the website and API
```bash
python -m uvicorn openalbedo.api.app:app --host 127.0.0.1 --port 8050
```
Open in your browser:
- **Open Explorer** (no account): `http://127.0.0.1:8050/explorer`
- **Deep Explorer** (free account): `http://127.0.0.1:8050/explorer/deep`
- **Bhubaneswar report**: `http://127.0.0.1:8050/reports/bhubaneswar`
- **Maps**: `http://127.0.0.1:8050/maps`
- **Developers** (free API guide): `http://127.0.0.1:8050/developers`
- **Contribute**: `http://127.0.0.1:8050/contribute`
- **API reference**: `http://127.0.0.1:8050/docs`

### 4. Re-Run Full Overture Maps Citywide Ingestion
```bash
python -u scripts/ingest_overture_bhubaneswar.py
```

---

## Deployment Notes

- The Bhubaneswar building index (232k+ footprints) and world tiles are **not** shipped in the Docker image. Mount a data volume at `/app/data` (or run the ingestion scripts) before serving municipal dashboards.
- Set `OPENALBEDO_ADMIN_KEY` to enable the `/admin` dashboard and municipal bootstrap.
- For reverse-proxy deployments, set `OPENALBEDO_TRUST_PROXY=1` so client IPs and schemes are resolved correctly.
- GPU inference is recommended for citywide batch runs; CPU works for development.

## Authors & License

Founded and built by **Jibitesh Kumar Mishra** and **Ankita Singh**, with open-source contributors.
Released under the [MIT License](LICENSE).
