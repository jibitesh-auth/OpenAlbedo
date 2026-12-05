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
   - Run `python infrastructure/sovereign_tiles/build_sovereign_map.py --region asia/india/eastern-zone` (requires Java 21+ and free Geofabrik `.osm.pbf`) to compile every road, colony, lane, and town label in your region into a single sovereign `.pmtiles` archive you own completely.

## Keeping the world map up to date

`.github/workflows/expand_world_map.yml` builds and refreshes every region on the Hugging Face
dataset (`openalbedo/openalbedo-world-map`). Each region is written over its old file under the
same name, so the map's address never changes.

| How it runs | What it builds |
|---|---|
| Daily, 04:23 UTC | `update`: missing regions first, then the 40 published longest ago (older than 7 days). The whole world is renewed about every two weeks. |
| By hand, `full` | Every region in one run: about 510 regions, 8 at a time, roughly a day. |
| By hand, `single-region` | One Geofabrik path, for example `asia/india/eastern-zone`. |
| Monthly, and by hand with *search data* ticked | GeoNames, and Overture places in 10-degree squares (`places/places_n20e080.db.gz`). |

A region Geofabrik refuses today is left as it is; it stays the oldest, so tomorrow's run takes
it first. The run itself stays green. When Geofabrik cannot be reached at all, the region list
comes from `data/geofabrik_regions.json`; refresh it with
`python scripts/discover_geofabrik_regions.py --save-list`.

The app downloads a places square the first time someone searches inside it, so a server only
keeps the parts of the world people use. Set `OPENALBEDO_PLACES_FROM_HF=0` to turn that off.
