# OpenAlbedo Sovereign Zero-Cost Map Pipeline (`$0/month`)

OpenAlbedo fuses scattered open-source global datasets cleanly on consumer hardware without paid tile APIs:

1. **Unified Building Footprints (`data/world_tiles/`)**
   - Automatically hydrates `0.04° x 0.04°` (~4.4 km x 4.4 km) persistent GeoParquet city tiles from Overture Maps Azure (unifying Google Open Buildings + Microsoft Buildings + OpenStreetMap), capped at **250 MB LRU** so a laptop SSD stays clean.
   - Pre-warm any priority city/district:
     ```powershell
     python scripts/prewarm_cities.py --cities rourkela_chhend rourkela_nit cuttack puri
     ```

2. **Federated Country-by-Country Open Ultra-HD Orthophotos**
   - Automatically overlays zero-key national open aerial servers (strictly bounded per country) directly above ESRI 30 cm + Sentinel-2 10 m Earth:
     - USA: USGS National Map (`USGSImageryOnly`, public domain)
     - France: IGN `BD ORTHO` (`20 cm`)
     - Netherlands: PDOK `Actueel_orthoHR` (`8 cm`)
     - Switzerland: swisstopo `SWISSIMAGE` (`10 cm`)

3. **Optional 100% Offline / Self-Hosted Vector `.pmtiles` Builder (`Planetiler + Geofabrik`)**
   - Run `python infrastructure/sovereign_tiles/build_sovereign_map.py --region india/odisha` (requires Java 21+ and free Geofabrik `.osm.pbf`) to compile every road, colony, lane, and town label in your state (`~45 MB`) or all of India (`~2.5 GB`) into a single sovereign `.pmtiles` archive you own completely.
