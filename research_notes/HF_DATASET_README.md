---
license: odbl
task_categories:
  - tabular-classification
  - image-classification
tags:
  - geospatial
  - pmtiles
  - openstreetmap
  - urban-heat-island
  - albedo
  - solar-routing
  - geonames
pretty_name: OpenAlbedo World Map
---

# OpenAlbedo World Map (`openalbedo/openalbedo-world-map`)

Global sovereign vector tile archives (`.pmtiles`) and GeoNames FTS5 gazetteer (`openalbedo_geonames.db.gz`) powering **OpenAlbedo** — an open-source urban albedo, microclimate, and indoor wet-bulb heat-stress simulator.

## Contents
- `openalbedo-*.pmtiles`: Planetiler-compiled OpenStreetMap vector tilesets organized by Geofabrik region.
- `openalbedo_geonames.db.gz`: Compressed SQLite FTS5 global place-search index (12M+ places).

## Co-Authors & Maintainers
- **Jibitesh Kumar Mishra** (`jibitesh-auth`)
- **Ankita Singh** (`ankita-auth`)

## Source Code
- GitHub: https://github.com/jibitesh-auth/OpenAlbedo

## License
Open Data Commons Open Database License (ODbL), derived from OpenStreetMap and GeoNames.
