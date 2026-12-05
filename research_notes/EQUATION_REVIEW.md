# Equation review — December 2026

Scope: every physical equation in `openalbedo/core` that feeds a number shown to users.
Each item was checked against its source, re-derived where possible, and benchmarked.
Reproduce the numbers with `tests/test_equation_review.py`.

## Summary

| # | Equation | Code | Verdict |
|---|---|---|---|
| 1 | Indoor rise ΔT_in = Π · q_abs / h_ext, Π = U_a / (G_loss + U_a) | `crims.calc_indoor_temperature`, `calc_mishra_singh_number` | **Valid.** Exact steady-state solution of a two-node network (roof surface, indoor air). Re-derived independently; matches to 1e-9. |
| 2 | Series assembly 1/U_a = 1/h_ext + 1/U_mat + 1/h_in | `calc_assembly_conductance` | Valid (standard). |
| 3 | Ventilation G_vent = H · ACH/3600 · ρc_p | `calc_ventilation_conductance` | Valid per unit floor area; assumes floor area = roof area. |
| 4 | Arden Buck saturation vapour pressure | `calc_saturation_vapor_pressure` | Valid; constants correct. |
| 5 | Indoor RH at constant vapour pressure | `calc_indoor_relative_humidity` | Valid when there is no indoor moisture source (cooking, people add moisture: RH is a lower bound). |
| 6 | Stull (2011) wet-bulb | `calc_stull_wet_bulb` | **Used outside its range.** Fitted for T ≤ 50 °C. Indoor air here reaches 48–59 °C. Overestimates by 0.5–1.2 °C (below). **Fixed:** engine now uses the exact psychrometric solution (`calc_wet_bulb`). |
| 7 | Absorbed sunlight q = (1 − α) · I · cos θz | `calc_indoor_temperature` | **Ambiguous input.** If I is global horizontal irradiance (what weather APIs return) the cosine is applied twice: −1.15 °C bias in T_in for a metal roof. |
| 8 | h_ext = h_conv + SVF · h_rad, using the *street-floor* SVF | `calc_effective_exterior_dissipation` | **Wrong surface.** A roof sees nearly the whole sky; street SVF cuts its longwave loss and adds up to +2.1 °C indoors at SVF 0.3. **Fixed:** callers now pass the roof SVF. Still open: no sky-temperature depression and one emissivity for all roofs (bare metal emits far less than paint); these bias in opposite directions. |
| 9 | Street SVF = cos(arctan(2H/W)) | `geometry.calculate_sky_view_factor` | Valid for the centre of an infinite canyon floor (Oke 1987). |
| 10 | Canyon gate: block white coating if street SVF < 0.35 | `evaluate_canyon_intervention_safety` | **Physically inconsistent.** Reflected light from a roof only reaches facades that rise above it; the same module already states a roof "sees the full sky". **Fixed:** gate now uses the roof SVF with estimated neighbour heights. |
| 11 | Tilted-roof correction with sky fraction (1 + cos γ)/2 | `lambertian_tilt_correction` | Valid (isotropic sky). |
| 12 | Cook-Torrance BRDF (Beckmann D, Schlick F, Cook-Torrance G) | `glint.py` | Form valid. Fresnel F0 from a real index n = 1.85 gives 0.09, a dielectric value; bare steel/zinc is ≈ 0.5–0.6 and needs a complex index. Glare is under-predicted for clean metal. |
| 13 | Sentinel-2 broadband albedo (Bonafoni & Sekertekin 2020) | `radiometry.py` | Coefficients sum to 1.000 and match the cited model. Valid for 10–20 m pixels, not single roofs. |
| 14 | sRGB linearisation (DN/255)^2.2 and BT.601 luminance as albedo | `radiometry.py` | **Approximation with large error at dark tones.** True sRGB is piecewise; and ESRI mosaics are colour-balanced, not calibrated reflectance. Explains implausible values such as α = 0.06 on a metal roof seen in the Explorer. Needs field calibration. |
| 15 | 8 PM / 11 PM night values | `simulate_building_thermodynamics` | Heuristic (fixed decay τ = 5.2 h, RH + 15 %). Label as indicative. |
| 16 | 24 h RC model, τ = C · R | `simulate_24h_transient_indoor_microclimate` | Valid first-order model. With defaults τ ≈ 2.8 h, so it does **not** support the "8-hour lag" previously claimed on the website (removed). |

## Benchmarks

Wet-bulb, Stull vs exact psychrometric solution (ASHRAE Fundamentals 2017 ch. 1, eq. 33), sea level:

| Case | T (°C) | RH (%) | Stull | Exact | Error |
|---|---|---|---|---|---|
| Mild outdoor | 30.0 | 70 | 25.60 | 25.50 | +0.09 |
| Bhubaneswar outdoor peak | 41.5 | 55 | 33.28 | 32.75 | +0.53 |
| Indoor, cool membrane roof | 44.6 | 46.8 | 34.07 | 33.32 | +0.75 |
| Indoor, metal roof α 0.28 | 50.0 | 35.6 | 35.36 | 34.30 | +1.06 |
| Indoor, metal roof α 0.06 | 52.6 | 31.3 | 35.92 | 34.75 | +1.18 |

Consequence (corrected after the re-run below): absolute indoor wet-bulb falls by 1.0–1.4 °C and cool-roof wet-bulb relief by about a quarter. The earlier statement here that "several roof types fall below 34 °C" was wrong for Bhubaneswar: the city's roofs are metal or concrete, outdoor wet-bulb is already 32.75 °C, and 232,139 of 232,140 buildings stay above 34 °C. Cool membrane roofs would fall below 34 °C (32.9 °C), but none are mapped there.

Model sensitivity for one metal home (α 0.28, 41.5 °C, 55 % RH, 920 W/m²):

| Change | Indoor T_in |
|---|---|
| As coded | 50.03 °C |
| Treat 920 W/m² as horizontal irradiance (no extra cosine) | 51.18 °C |
| Street SVF 0.6 applied to roof | 51.13 °C |
| Street SVF 0.3 applied to roof | 52.16 °C |

## New in this review

**Exact wet-bulb** — `crims.calc_psychrometric_wet_bulb`. Bisection on the psychrometric energy balance with Arden Buck saturation. Matches standard chart values to 0.2 °C (25/50 → 17.9, 30/50 → 22.0, 35/40 → 24.1), equals dry-bulb at saturation, and has no temperature limit.

**Roof sky view** — `geometry.calculate_roof_sky_view_factor`. For a roof of height H_r between neighbours of height H_n across a street of width W, by Hottel's crossed strings:

  SVF_roof = cos(arctan(2 · max(0, H_n − H_r) / W))

It reduces to the street formula when H_r = 0 and to 1 when the roof is level with or above its neighbours. Gating on SVF_roof < 0.35 blocks a white coating only where taller buildings would actually receive its reflection.

## Applied (December 2026)

Both corrections are switched on across every compute path, and the Bhubaneswar report was regenerated.

**Wet-bulb.** One algorithm in six places, all checked against each other:
Python core (`crims.calc_psychrometric_wet_bulb`, alias `calc_wet_bulb`), Numba (`_nb_wet_bulb`),
NumPy and PyTorch (`accelerator.wet_bulb_np`, `_wet_bulb_torch`), native CUDA (`dev_wet_bulb` in
`crims_kernels.cu`) and the browser (`exactWetBulb` in `dashboard.js`). Solver: safeguarded Newton from the
Stull estimate, bracketed in [−60 °C, T]; converges to < 1e-9 K in 3–5 steps, 15 µs per call in Python.
Agreement with 80-step bisection over −20…70 °C, 1…99.5 % RH: < 1e-9 K. NumPy / torch / Numba vs scalar:
< 3e-14 K. CUDA device code (compiled as C for the check, no `nvcc` here): < 6e-13 K. JavaScript: identical to 9 decimals.

**Roof sky view.** `geometry.estimate_neighbour_heights` gives, for each roof, the upper-quartile height of the
other buildings within R = √A/2 + W + √(median A)/2 (a k-d tree over the 16 nearest; 0.9 s for 232,140 roofs,
identical to an exhaustive search on a 20,000-roof sample). SVF_roof then drives both the coating gate and h_ext,
in the policy engine, the pipeline, the Explorer area endpoint, the batch API and the city batch. Single-building
requests accept an optional `neighbour_height_m`; without it the neighbours are taken as level (SVF_roof = 1).

**Bhubaneswar, before → after** (41.5 °C, 55 % RH, 920 W/m²):

| Figure | Stull + street SVF | Exact + roof SVF |
|---|---|---|
| Outdoor wet-bulb | 33.28 °C | 32.75 °C |
| Mean indoor air, baseline | 53.33 °C | 52.61 °C |
| Mean indoor air relief | 7.63 °C | 7.17 °C |
| Mean indoor wet-bulb relief | 1.71 °C | 1.26 °C |
| Metal roofs: indoor wet-bulb | 36.77 °C | 35.38 °C |
| Metal roofs: air / wet-bulb relief | 10.04 / 2.17 °C | 9.74 / 1.69 °C |
| Scenario III wet-bulb relief | 2.31 °C | 1.85 °C |
| Buildings above 34 °C wet-bulb | 232,140 | 232,139 |
| Roofs gated from coating | 36 | 9 |
| Full-city run | 3.3 s | 7.0 s (neighbour search + exact solver) |

Found and fixed alongside: the PyTorch-GPU branches of `batch_canyon_bounces` and `batch_cook_torrance`
contained a pasted copy of the CRIMS code with undefined variables and would have raised on any CUDA host.
The platform database now re-applies modeled results when the enriched GeoParquet is regenerated.

## Recommended order of work

1. ~~Switch wet-bulb to the exact solver in all compute paths; regenerate the city report.~~ Done.
2. ~~Gate roofs on SVF_roof using neighbour heights; use SVF_roof in h_ext.~~ Done.
3. Define the irradiance input as horizontal (GHI) and drop the extra cosine, or rename it to direct-normal and add a diffuse term.
4. Add sky-temperature depression and per-material thermal emittance to the roof surface balance.
5. Use a complex refractive index for metal Fresnel reflectance.
6. Calibrate image-derived albedo against field measurements (spectroradiometer or albedometer on 30+ roofs across materials) before publishing absolute indoor temperatures; until then present results as relative rankings.

## Validation needed (none exists yet)

- Indoor air temperature and humidity loggers in 20–40 homes across roof types, one hot season.
- Roof surface temperature (IR thermometer) and albedometer readings on the same roofs.
- Report RMSE and bias of T_in and T_wb,in per roof type; publish alongside every city report.
