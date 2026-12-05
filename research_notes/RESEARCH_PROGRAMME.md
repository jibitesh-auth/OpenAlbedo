# OpenAlbedo research programme

What we want to find out next, why it matters, and how we will know if we are right.
Every project uses free data and free compute only. Each one ends in something the
products can use, not only a paper.

Last revised: December 2026. Results and the field plan are near the top.

## Where the model stands

For every building we estimate:

- the roof's broadband reflectance (albedo) from aerial imagery, calibrated with Sentinel-2;
- the room's peak air and wet-bulb temperature on a local hot afternoon (CRIMS, `core/crims.py`);
- the local design afternoons from five years of ERA5 (`ingestion/climate.py`);
- day and night through the worst recorded three-day spell, hour by hour
  (`core/heat_dose.py`):
  - the roof surface and the heat it gives the street;
  - the room's peak and its coolest point at night;
  - the heat dose (degree-hours of indoor wet-bulb above 28 °C).

## Results so far

**Roof surface against Landsat (project 1), December 2026.**
`scripts/check_against_landsat.py` compares modelled roof temperatures with Landsat 8/9
Collection 2 surface temperature at the time of each clear pass. Both are averaged to 90 m
blocks, and roofs are mixed with the satellite's own ground temperature.

<!-- results table: filled from data/validation/*.json -->
| Place | Clear passes | Blocks scored | Afternoon model: RMSE / bias (°C) | Day-and-night model: RMSE / bias (°C) | Afternoon: average roof vs satellite | Day-and-night: average roof vs satellite |
|---|---|---|---|---|---|---|
| Phoenix, downtown | 3 (2024-07-10, 2024-06-16, 2024-08-19) | 207 | 16.03 / +15.33 | 2.28 / -0.84 | +28.5 | -4.1 |
| Delhi, Chandni Chowk | 3 (2024-06-03, 2024-05-26, 2024-05-18) | 63 | 11.50 / +11.09 | 1.43 / -0.74 | +26.3 | -2.0 |
| Bhubaneswar, Old Town | 3 (2024-04-16, 2024-03-30, 2024-03-22) | 81 | 10.29 / +10.12 | 1.27 / +0.34 | +32.6 | +0.3 |

Phoenix is the weakest: the model reads about 0.8 °C cool per block and 4.1 °C cool for the
average roof. Likely causes:
- the dry desert sky;
- bright ground that heats faster than our ground estimate;
- roof materials outside the five classes the classifier knows.

That is a lead for project 2 (emissivity) and for adding desert roof types.

What this told us:

1. **The steady afternoon roof balance was badly wrong.** It ran 10 °C too hot per block,
   and about 33 °C too hot for the average roof. It assumed full afternoon sun on a roof
   already in balance, and a fixed linear loss to the sky.
2. **The day-and-night model is within 1.3–2.3 °C per block** (RMSE), with no fitting to the
   satellite at all.
   Storage in the roof and proper radiation to the sky make the difference.
3. **The products now use it.** Every analysis takes its roof surface and heat to the street
   from the day-and-night model whenever local weather is available.

This is one comparison at a time of day (about 10:30) when roofs are still warming. The
afternoon peak, which matters most, is checked by ECOSTRESS passes (still to do) and by
handheld measurements (field task F2 below).

Rows above were re-run on 4 December 2026 after the roof-material fix described next. The
earlier numbers are kept in `data/validation/archive/`.

**Roof material was being guessed from footprint size (found 4 December 2026).**
The importer treated any footprint under about 42 m² with no recorded height as a one-storey
shack, labelled it "informal housing" and gave it a metal roof. Nothing in the data said so.

- In Bhubaneswar this caught 88,337 of 232,140 buildings (38%). Old Town showed 400 out of
  400 "informal" metal roofs. Small footprints there are mostly ordinary concrete houses.
- Overture and OSM record roof material for none of Bhubaneswar's buildings. So material is
  now "assumed concrete" unless the map says otherwise, and the products say "assumed".
- "Informal" is now used only when the map itself tags a building as a shanty or slum.

Effect, checked against Landsat:

| Old Town, Bhubaneswar | Before the fix | After |
|---|---|---|
| RMSE per 90 m block | 1.74 °C | 1.27 °C |
| Bias per block | +1.11 °C | +0.34 °C |
| Average roof vs satellite | +3.4 °C | +0.3 °C |
| Citywide mean room temperature, 2 pm design day | 52.6 °C | 49.3 °C |

Phoenix improved most: 3.62 to 2.28 °C. Its small sheds and garages had also been made metal
shacks. Delhi kept its error (1.40 to 1.43 °C) but now reads 0.7 °C cool. Chandni Chowk does have
metal and asbestos-cement sheet roofs, and "assumed concrete" misses them. Material is now
the largest open gap in the model. Project 15 is about closing it.

**Heat dose (project 4), built December 2026.** In Old Town, Bhubaneswar, through the worst
spell on record (from 28 May 2024):

| Roof | Room peak | Coolest at night | Dose (°C·h above 28 °C wet-bulb) | Dose with a cool roof |
|---|---|---|---|---|
| Metal sheet | 61.6 °C | 29.9 °C | 187 | 102 |
| Concrete slab | 45.8 °C | 31.8 °C | 153 | 99 |
| Clay tile | 53.7 °C | 29.4 °C | 156 | 102 |

The ranking by 2 pm peak and the ranking by dose disagree. A concrete home is never the
hottest at 2 pm, but it gets no relief at night. This is the main reason to plan by dose.

## Benchmarks we publish

Every benchmark has a fixed method, so anyone can re-run it. Results go on the Science page
as they arrive, good or bad.

| ID | What is checked | Against | Target | Status |
|---|---|---|---|---|
| B1 | Roof surface, 90 m blocks | Landsat 8/9 surface temperature | RMSE under 3 °C | Done for three cities (above) |
| B2 | Roof surface, single roofs | Handheld infrared readings (F2) | RMSE under 4 °C | Needs field work |
| B3 | Room peak and night low | Indoor loggers (F1) | Error under 2 °C; rank correlation above 0.7 | Needs field work |
| B4 | Room heat dose | Indoor loggers (F1) | Within 20% | Needs field work |
| B5 | Roof material | Street survey labels (F3) | Accuracy above 85% | Needs field work. Landsat alone cannot do it at 90 m (project 15) |
| B6 | Roof albedo | Albedometer readings (F4) | RMSE under 0.05 | Needs field work |
| B7 | Effect of a cool coating | Paired coated and uncoated homes (F5) | Within 1 °C of measured relief | Needs a partner programme |
| B8 | Map completeness | Buildings counted on foot (F3) | Under 5% missing | Needs field work |

## Field programme: what Jibitesh and Ankita do on the ground

Satellites can check roofs. Only people can check rooms. These tasks produce the evidence
that makes the website's claims trustworthy, and each one maps to a benchmark above.

**Before anything: consent and privacy.**
- Use a one-page consent form in Odia and English.
- Record homes by building ID only, never by name or phone number.
- Readings belong to the household, which can withdraw at any time.
- Publish only building-level, anonymised data.

**F1. Indoor loggers in 30 top-floor rooms (B3, B4).**
- **Homes:** 10 metal, 10 concrete, 10 tile, in Old Town and one informal settlement.
- **Placement:** one temperature-humidity logger per room at 1.5 m, away from windows, the
  stove and direct sun. Log every 10 minutes from mid-April to the end of June.
- **Outdoor reference:** one logger outdoors in shade, in a vented white box.
- **Low-cost option:** Bluetooth thermo-hygrometers with the open-source logging firmware.
  Calibrate them all side by side for 48 hours before installing.
- **If buying is not possible:** borrow from a university department (civil, architecture or
  physics), or ask a heat-action partner to lend them.

**F2. Roof surface readings on Landsat days (B2).**
- **Dates:** take them from the USGS acquisition calendar for path/row 139-140/046 (about
  10:30 local).
- **Readings:** on those mornings, and at 2 pm, use a handheld infrared thermometer on 50
  roofs. Set emissivity 0.95 for painted or concrete roofs. Note bare metal separately,
  because the reading is wrong without its true emissivity.
- **Records:** time, material, colour, and a photo for each roof.

**F3. Walk survey of 500 roofs (B5, B8).**
- **Roofs:** take a geotagged photo of each roof from a terrace or a safe vantage point.
  Label its material, colour, coating, solar panels and plants.
- **Buildings:** count the buildings on each surveyed block, to measure what the map misses.
- **Into the system:** every label goes into the contribution system, so it also trains the
  roof classifier.

**F4. Albedo on 20 roofs (B6).**
- **Measurement:** borrow an albedometer (an upward and a downward pyranometer) from a
  university. Measure at midday under a clear sky.
- **Roofs:** cover each material, including freshly coated ones.

**F5. Paired coating study (B7).**
- **Partner:** work with the municipality or an NGO running a cool-roof programme.
- **Design:** before coating, put loggers in pairs of similar neighbouring homes, one coated
  and one not. Record two weeks before and four weeks after.
- **Why it matters:** this is the strongest evidence a city can get: measured relief per
  home, compared with what OpenAlbedo predicted.

**F6. Who lives under the roof.**
- **Questions:** with consent, record people per room, ages (under 5, over 65), fans and
  coolers, ceiling type, and sleeping location on hot nights.
- **Why it matters:** this calibrates occupancy (project 8) and tells us which room to model.

**Order.** F3 and F2 first: no equipment beyond a phone and an IR thermometer. F1 next: it
needs the hot season, so loggers go in by mid-April. F5 depends on a partner.

---

## 1. Check every roof against space (validation)

**Question.** How close is our modelled roof surface temperature to what satellites measure?

**Why.** Without this, every number we show is unverified. With it, we can say how wrong
we are, everywhere, for free.

**Data.**
- ECOSTRESS land surface temperature: 70 m, from the Space Station. It passes at different
  times of day, so it sees afternoon peaks and nights. Free from NASA LP DAAC / AppEEARS.
- Landsat 8/9 thermal: 100 m, resampled to 30 m, about 10:30 local time.
- The same-day ERA5 hour for the air temperature and sunlight at the overpass time.

**Method.**
1. For each clear overpass, run the outdoor model for every roof with that hour's weather.
2. Mix roofs and ground into each pixel by area. Ground temperature comes from a simple
   surface model with land-cover albedo.
3. Compare modelled and observed pixels, stratified by roof class, city and time of day.
4. Separate random error from bias. Bias by roof class tells us which parameter is wrong.

**Validation.** Per-pixel RMSE and bias. The target is RMSE under 3 K for pixels that are
more than 50% roof.

**Ships as.** A "checked against satellite" badge per city, and published error bars.

**Status.** Built and run (see Results so far). Next: ECOSTRESS afternoon and night passes.

## 2. Measure emissivity instead of assuming it

**Question.** Can we tell bare metal from painted metal from space, and correct its heat
loss to the sky?

**Why.** Bare galvanised steel has an emissivity near 0.25, so it cannot shed heat by
radiation. That is the single largest physics error for the roofs that matter most.

**Data.**
- ECOSTRESS multi-band thermal emissivity.
- ASTER Global Emissivity Dataset (100 m, free).

**Method.**
1. Joint inversion per roof class, combining the roof's visible appearance and the thermal
   emissivity of pixels dominated by that class.
2. Learn a mapping from the material classifier's output to emissivity.

**Ships as.** A per-roof emissivity in place of the single value, and a new answer for
owners: "paint it" versus "it is already painted".

## 3. Calibrated albedo from Sentinel-2, sharpened by footprints

**Question.** Can we get calibrated broadband albedo per roof from 10 m Sentinel-2, even
though roofs are smaller than a pixel?

**Why.** Esri imagery is a display mosaic. Its colours are tone-mapped, its dates are mixed,
and it is not physically calibrated. Sentinel-2 is calibrated surface reflectance, every five
days, free.

**Method: footprint-constrained unmixing.**
1. Every 10 m pixel is a known mix of the roofs and ground inside it: we know the
   footprints and the sensor's point spread.
2. Across many clear dates, solve a constrained least-squares problem for each roof's
   reflectance in each band.
3. Convert to broadband with Liang's (2001) narrowband-to-broadband coefficients.
4. Use Esri imagery only for what it is good at: shape, texture and material class.

**Validation.**
- Field spectroradiometer readings (the schemas already exist in the API).
- Large roofs that fill whole pixels, as an internal check.

**Ships as.** Calibrated albedo with an uncertainty for each roof.

**Novelty.** Unmixing with fixed building geometry is known in research. Running it
operationally at building level, for whole countries, as open data, is not something we know
to exist.

## 4. Heat dose, not just peak (nights and thermal mass)

**Question.** How many hours does each room spend above a dangerous wet-bulb, through the
whole heatwave, day and night?

**Why.**
- People die after several hot nights, not from one afternoon.
- A concrete roof is cooler at 2 pm than tin, but it releases that heat all night.
- Ranking by peak alone can put the wrong homes first.

**Method.**
1. Replace the steady afternoon with a two-node RC model (roof slab and room air), driven by
   the real hourly ERA5 series of the worst three-day spell in each of the five years.
2. Take thermal mass and U-value from roof class.
3. Report degree-hours above 28 °C and 31 °C indoor wet-bulb.

**Validation.**
- ECOSTRESS night passes for the slab.
- Project 6 for room air.

**Ships as.** "Hours of dangerous heat per night" for every building, and plans ranked by
person-hours of danger avoided.

**Status.** Built. It runs on every analysis in both Explorers, and its roof temperatures
replaced the afternoon ones after project 1.

## 5. Heights for every building

**Question.** Can every building on the map get a height, including in India and Africa
where OpenStreetMap has almost none?

**Why.** Heights drive sky view, shading, the 3D map, and how many people live under a roof.

**Data, all free and open.**
- Google Open Buildings 2.5D Temporal (heights from Sentinel-2 for the Global South,
  CC BY 4.0).
- GHSL Built-H (100 m).
- National LiDAR where it exists (USGS 3DEP and several European countries).

**Method.**
1. Conflate heights onto our footprints by overlap.
2. Keep OSM `height` and `building:levels` where present.
3. Record the source of each height so users can see it.

**Validation.** Hold out buildings that do have OSM heights, and report error by source.

**Ships as.**
- Heights in the world map files on Hugging Face.
- Better 3D.
- Better sky view in every analysis.

## 6. Indoor truth from people who live there

**Question.** Does the modelled room temperature match real rooms?

**Why.** This is the claim that matters most and the one no satellite can check.

**Method.**
1. Contributors record room temperature and humidity with any thermometer-hygrometer, at a
   stated time, through the contribution programme.
2. Readings are tied to the building, never to a person's location trail. The reporter is an
   anonymous id, as for map edits.
3. Each reading earns points like a map fix.

**Analysis.**
- Hierarchical model of residuals by roof class and city.
- Compare with the hour's ERA5 weather, not the design day.

**Known prior art.** Overeem et al. (2013) recovered city air temperature from phone battery
temperatures. A phone app could do the same indoors with consent. We would only do that in a
separate app, with readings aggregated per building.

**Ships as.**
- A per-class correction to Π_MS.
- A public "model versus homes" chart that updates as readings arrive.

## 7. From heat flux to degrees in the street

**Question.** If a ward coats its roofs, how many degrees cooler is the street air at
pedestrian height?

**Why.** Councils ask in degrees, not kilowatts.

**Method.**
1. Bulk canopy-layer budget per 500 m cell: the change in heat flux divided by
   ρ c_p, wind speed and mixing height, with wind and boundary layer from ERA5 for the
   design hour.
2. Calibrate the bulk coefficient against citizen weather stations that publish openly, and
   against official stations.
3. Compare with published field results for cool roof programmes.

**Ships as.** "Street air cooler by about x °C" per plan, with a stated range.

## 8. Who is under the roof

**Question.** How many people, and how many vulnerable people, does each roof shelter?

**Method.**
1. Spread WorldPop or GHS-POP 100 m population onto footprints by building volume
   (dasymetric mapping, which needs project 5's heights).
2. Add WorldPop age structure for people over 65 and under 5.

**Ships as.** Plans that optimise person-hours of danger avoided for each rupee. This is
already people-weighted, but on rough occupancy today.

## 9. Satellite-verified cool roofs

**Question.** When a roof is coated, can we see it from space and record it automatically?

**Why.** Cities pay for coatings and cannot check them. Funders want verification. Our own
contributors claim fixes.

**Method.**
1. Change detection on per-roof Sentinel-2 albedo (project 3): a step change of more than
   0.15 that persists.
2. Confirm with the next clear Esri update.

**Ships as.**
- A public registry of verified cool roofs per city.
- Automatic credit to contributors who reported them.
- Progress tracking in Deep Explorer projects.

## 10. Cool routes on the map

**Question.** Which way to walk is coolest at a given hour?

**Method.**
1. Use building heights (project 5) and the sun's position to compute shade on every
   street segment, hour by hour, for the design day.
2. Add surface type: asphalt, paving or trees.
3. Publish it as a layer and as a routing cost in the map API.

**Privacy.** Routing needs no location storage. If an app ever shares live positions, only
opt-in counts per road segment are kept (see the privacy rules in `ENGINEERING.md`).

**Ships as.** A shade layer and a "cool route" option for any app built on OpenAlbedo Maps.

## 11. Heat dose in 2050

**Question.** How much worse does each room's heat dose get by 2050, and which roofs make a
home safe for the climate it will face, not today's?

**Method.**
1. Take the 2041–2060 change from NASA NEX-GDDP-CMIP6 (free, 25 km, several models) for
   temperature and humidity.
2. Add the monthly change to the five ERA5 years. This is the delta method: it keeps the
   real weather pattern and shifts it.
3. Re-run the heat-dose model.

**Ships as.** A "2050" toggle in Deep Explorer, and roofs ranked by future dose.

## 12. Uncertainty on every number

**Question.** How sure are we, for each roof?

**Method.**
1. Run a Monte Carlo over the inputs we know least: albedo (from the confidence score),
   material, ventilation, heat storage and occupancy.
2. Use 200 runs per area, vectorised, about 2 seconds.
3. Report a range and the chance that a room passes 32 °C wet-bulb.

**Ships as.** Ranges in place of single numbers, and plans that avoid spending on roofs we
are unsure about.

## 13. Nights without relief, and health

**Question.** Does the dose metric track harm?

**Method.**
1. With a health partner, compare district-level daily deaths or heatstroke admissions in
   past heatwaves against the population-weighted dose of the homes in each district.
2. Compare that against air temperature alone.

**Why.** If dose explains harm better than air temperature, it should become the trigger
for heat action plans. That would be a contribution well beyond this product.

## 14. A fast learned copy of the physics

**Question.** Can a small neural network trained on the physics model run the whole planet
in minutes?

**Method.**
1. Train on millions of runs of the heat-dose model, across climates and roof types.
2. Keep the physics model as the reference.
3. Test the network against held-out cities and the field data.

**Ships as.** Heat dose for every building in OpenAlbedo Maps, as a map layer.

---

## 15. Roof material without labels

**Why.** Metal sheet against concrete slab is the biggest single input to how hot a room gets.
Yet no open map records roof material for Indian cities (section "Results so far").

**First experiment: Landsat thermal unmixing, December 2026.**
`scripts/estimate_metal_share.py` runs every building through the day-and-night model twice,
once as metal and once as concrete, with the real weather of the three days before each pass.
It then solves each 90 m block for the metal share that matches Landsat:

    observed = (1 - s) * ground + s * (m * T_metal + (1 - m) * T_concrete)

Shares estimated from one pass were used to predict the others, never the same pass.
Result in Old Town, 5 clear passes, March to May 2024:

- Metal share of roof area: about 6%. This fits the fix above: thermally, Old Town is a
  concrete town.
- Out of sample, block-by-block shares did **not** beat "all concrete" (RMSE 1.63 °C against
  1.50 °C, over 20 pass pairs).
- Two passes a day apart, 15 and 16 April, on different satellites and paths, agreed
  strongly. Shares from one cut the other's error from 1.04–1.34 °C to about 0.35 °C.
  The same shares did not carry over to March or May.

So the block pattern is real for a day or two, then changes. Something that varies over
weeks is behind it, not roof material. Candidates: wet ground after pre-monsoon showers,
which our single ground temperature ignores; the viewing angle, as path 139 and path 140 see
walls differently; or roof dust. **Conclusion: Landsat at 90 m cannot map roof material
here.** It can bound the citywide share, and it can check a material map made another way.

**Next.**
1. **Per-roof imagery classifier.** Train on Esri tiles (30–50 cm), where corrugation, rust
   and sheet seams are visible. Use labels from:
   - the walk survey (F4);
   - roof reports from the Explorer, which the founders' console reviews;
   - tagged OSM roofs in other Indian cities.
   Benchmark B5 decides whether it ships.
2. **Ground temperature per block from land cover.** Test the wet-ground explanation by
   giving each block its own ground temperature (Sentinel-2 NDVI and NDWI).
3. **ECOSTRESS at 70 m, afternoon passes.** Metal and concrete differ most at 1–3 pm, not at
   10:30. Repeat the unmixing there.
4. **Show the range until then.** When material is assumed, run the building as metal and as
   concrete, and show both rooms, so the uncertainty is visible.

**Ships as.** A roof-material layer with a confidence for every building, and an honest range
in the Explorer meanwhile.

---

## Order and cost

| Order | Project | Needs | Compute |
|---|---|---|---|
| 1 | Satellite check (1) | ECOSTRESS, Landsat | Laptop, one city at a time |
| 2 | Heights (5) | Open Buildings 2.5D, GHSL | GitHub Actions, per region |
| 3 | Heat dose (4) | ERA5 hourly | Laptop |
| 4 | Sentinel-2 albedo (3) | Sentinel-2 L2A | Free Earth Engine or Copernicus quota |
| 5 | Indoor readings (6) | Contributors | None |
| 6 | Emissivity (2), street air (7), people (8) | As listed | Laptop |
| 7 | Verified roofs (9), cool routes (10) | Projects 3 and 5 | Actions |
| 2 (moved up) | Roof material (15) | Walk survey labels, Esri tiles, ECOSTRESS | Laptop GPU or Colab free tier |

All data above is free and openly licensed. ERA5 and Sentinel are Copernicus open licence.
ECOSTRESS and Landsat are public domain. Open Buildings is CC BY 4.0. WorldPop is CC BY 4.0.

## Papers this should produce

Each paper only after its validation is done:

1. Building-level roof temperature model checked against ECOSTRESS in five climates.
2. Footprint-constrained Sentinel-2 albedo for every roof in a country, as open data.
3. Indoor heat dose under different roof types, with citizen readings.

## References

- ASHRAE Handbook, Fundamentals, chapter 14: climatic design conditions (2% design days).
- Liang, S. (2001). Narrowband to broadband conversions of land surface albedo. *Remote
  Sensing of Environment* 76, 213–238.
- Overeem, A. et al. (2013). Crowdsourcing urban air temperatures from smartphone battery
  temperatures. *Geophysical Research Letters* 40, 4081–4085.
- Sherwood, S. C. and Huber, M. (2010). An adaptability limit to climate change due to heat
  stress. *PNAS* 107, 9552–9555.
- Vecellio, D. J. et al. (2022). Evaluating the 35 °C wet-bulb temperature adaptability
  threshold for young, healthy subjects. *Journal of Applied Physiology* 132, 340–345.
- Stull, R. (2011). Wet-bulb temperature from relative humidity and air temperature.
  *Journal of Applied Meteorology and Climatology* 50, 2267–2269.
