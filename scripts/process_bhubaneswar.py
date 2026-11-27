"""
OpenAlbedo: Large-Scale Municipal Batch Ingestion & Microclimate Processor.
Target: Bhubaneswar 128,421 Building Footprint Scale Simulation.

This production CLI script:
1. Ingests municipal building footprints (GeoJSON / GeoParquet)
2. Runs high-throughput Tier 1-4 OpenAlbedo processing:
   - Tier 1: Core Erosion (Erode 1.0m) and Pole of Inaccessibility (PIA)
   - Tier 2: Urban Canyon Gating (Sky View Factor SVF < 0.35 override)
   - Tier 3: Substrate CNN classification & Specular Glint Inversion
   - Tier 4: CRIMS space-to-indoor thermodynamics and Arden Buck humidity
3. Computes Municipal Scenarios I, II, and III
4. Exports GIS-ready enriched GeoJSON and municipal summary analytics.
"""

import os
import sys
import time
import json
import argparse
from typing import List, Dict, Any
from shapely.geometry import shape, mapping, Polygon

# Ensure package root is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from openalbedo.engine.pipeline import OpenAlbedoPipeline, BuildingAssessment
from openalbedo.models.cnn import RooftopMaterial
from openalbedo.api.app import get_pipeline


def run_batch_simulation(
    input_geojson_path: str,
    output_geojson_path: str,
    output_summary_path: str,
    t_amb: float = 41.5,
    rh_amb: float = 55.0,
    i_solar: float = 920.0,
    target_albedo: float = 0.72,
    city_area_m2: float = 135000000.0, # 135 km2 (Bhubaneswar Municipal Area)
):
    print("=" * 70)
    print(" OPENALBEDO: MUNICIPAL URBAN REFLECTION & MICROCLIMATE PIPELINE")
    print(" Target Testbed: Bhubaneswar, Odisha, India")
    print(f" Ambient Heatwave Conditions: {t_amb} °C, {rh_amb}% RH, {i_solar} W/m²")
    print("=" * 70)

    start_time = time.time()

    # Load input features
    print(f"[*] Ingesting building footprint features from: {input_geojson_path}")
    with open(input_geojson_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    features = data.get("features", [])
    total_buildings = len(features)
    print(f"[+] Loaded {total_buildings:,} building footprints.")

    # Initialize OpenAlbedo Pipeline
    print("[*] Initializing OpenAlbedo Pipeline (MobileNetV3 Substrate CNN & CRIMS)...")
    pipeline = get_pipeline()

    evaluated_features = []
    assessments: List[BuildingAssessment] = []

    print("[*] Executing Tier 1-4 coupled simulations...")
    sim_start = time.time()

    for idx, feat in enumerate(features, start=1):
        props = feat.get("properties", {})
        geom = shape(feat.get("geometry", {}))
        
        building_id = props.get("building_id", f"BLD_{idx:06d}")
        height_m = float(props.get("height_m", 4.0))
        street_width_m = float(props.get("street_width_m", 12.0))
        observed_albedo = float(props.get("albedo_base", props.get("observed_albedo", 0.22)))
        override_mat = props.get("material", None)
        override_mat_enum = None
        if override_mat:
            for m in RooftopMaterial:
                if m.value.lower() == str(override_mat).lower() or m.name.lower() == str(override_mat).lower():
                    override_mat_enum = m
                    break

        if not isinstance(geom, Polygon):
            geom = geom.envelope

        area_m2 = float(props.get("area_m2", 0.0))

        # Run pipeline
        assessment = pipeline.evaluate_building(
            building_id=building_id,
            footprint_polygon=geom,
            height_m=height_m,
            street_width_m=street_width_m,
            observed_albedo=observed_albedo,
            override_material=override_mat_enum,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=i_solar,
            roof_area_m2=area_m2 if area_m2 > 0 else None,
        )
        assessments.append(assessment)

        # Update feature properties
        enriched_props = dict(props)
        enriched_props.update({
            "building_id": assessment.building_id,
            "predicted_material": assessment.material.value,
            "material_confidence": round(assessment.material_confidence, 2),
            "albedo_observed": round(assessment.baseline_albedo, 3),
            "albedo_corrected": round(assessment.surface_albedo, 3),
            "sky_view_factor": round(assessment.svf, 3),
            "is_specular_glint_removed": assessment.is_specular_glint_removed,
            "roof_area_m2": round(area_m2 if area_m2 > 0 else geom.area, 1),
            "effective_cool_area_m2": round(assessment.effective_cool_area_m2, 1),
            "baseline_indoor_t_c": round(assessment.baseline_indoor_temp_c, 1),
            "baseline_indoor_twb_c": round(assessment.baseline_indoor_wet_bulb_c, 1),
            "post_retrofit_indoor_t_c": round(assessment.post_retrofit_indoor_temp_c, 1),
            "post_retrofit_indoor_twb_c": round(assessment.post_retrofit_indoor_wet_bulb_c, 1),
            "indoor_dry_bulb_relief_c": round(assessment.indoor_dry_bulb_relief_c, 1),
            "indoor_wet_bulb_relief_c": round(assessment.indoor_wet_bulb_relief_c, 1),
            "indoor_wet_bulb_exceedance_c": round(assessment.indoor_wet_bulb_exceedance_c, 1),
            "recommended_intervention": assessment.recommended_intervention,
            "priority_equity_rank_score": round(assessment.priority_equity_rank_score, 2),
        })

        evaluated_features.append({
            "type": "Feature",
            "id": assessment.building_id,
            "geometry": mapping(geom),
            "properties": enriched_props,
        })

        if idx % 500 == 0 or idx == total_buildings:
            rate = idx / (time.time() - sim_start)
            print(f"    - Processed {idx:,} / {total_buildings:,} buildings ({rate:.1f} bld/s)...")

    sim_elapsed = time.time() - sim_start
    print(f"[+] Simulation completed in {sim_elapsed:.2f}s ({total_buildings / max(0.001, sim_elapsed):.1f} bld/s).")

    # Generate Scenarios I, II, III
    print("[*] Synthesizing Municipal Scenarios I, II, and III...")
    
    # Scenario I: All compatible roofs (where effective_cool_area_m2 > 0)
    scen1_targets = [a for a in assessments if a.effective_cool_area_m2 > 0]
    scen1_cool_area = sum(a.effective_cool_area_m2 for a in scen1_targets)
    scen1_cooling_delta = 4.0 * (scen1_cool_area / city_area_m2)

    # Scenario II: Top 10% largest roofs (Efficiency prioritization)
    sorted_by_area = sorted(assessments, key=lambda a: a.effective_cool_area_m2, reverse=True)
    top_10_count = max(1, int(round(total_buildings * 0.10)))
    scen2_targets = [a for a in sorted_by_area[:top_10_count] if a.effective_cool_area_m2 > 0]
    scen2_cool_area = sum(a.effective_cool_area_m2 for a in scen2_targets)
    scen2_cooling_delta = 4.0 * (scen2_cool_area / city_area_m2)

    # Scenario III: Top 10% highest wet-bulb stress (Equity & Humanitarian triage)
    sorted_by_twb = sorted(assessments, key=lambda a: a.priority_equity_rank_score, reverse=True)
    scen3_targets = [a for a in sorted_by_twb[:top_10_count] if a.effective_cool_area_m2 > 0]
    scen3_cool_area = sum(a.effective_cool_area_m2 for a in scen3_targets)
    scen3_cooling_delta = 4.0 * (scen3_cool_area / city_area_m2)

    summary = {
        "city": "Bhubaneswar",
        "total_buildings_evaluated": total_buildings,
        "meteorological_conditions": {
            "t_amb_c": t_amb,
            "rh_amb_percent": rh_amb,
            "i_solar_w_m2": i_solar,
        },
        "scenarios": {
            "Scenario_I_All_Compatible": {
                "description": "Full citywide deployment across all structurally and geometrically safe rooftops.",
                "retrofitted_buildings_count": len(scen1_targets),
                "total_effective_cool_area_m2": round(scen1_cool_area, 1),
                "citywide_air_temperature_drop_c": round(scen1_cooling_delta, 3),
            },
            "Scenario_II_Efficiency_Priority": {
                "description": "Top 10% largest rooftops capturing maximum sensible heat mitigation per municipal rupee.",
                "retrofitted_buildings_count": len(scen2_targets),
                "total_effective_cool_area_m2": round(scen2_cool_area, 1),
                "citywide_air_temperature_drop_c": round(scen2_cooling_delta, 3),
            },
            "Scenario_III_Humanitarian_Equity": {
                "description": "Top 10% highest wet-bulb indoor stress zones (informal tin roof settlements).",
                "retrofitted_buildings_count": len(scen3_targets),
                "total_effective_cool_area_m2": round(scen3_cool_area, 1),
                "citywide_air_temperature_drop_c": round(scen3_cooling_delta, 3),
            },
        },
        "performance": {
            "total_elapsed_seconds": round(time.time() - start_time, 2),
            "throughput_buildings_per_sec": round(total_buildings / max(0.001, sim_elapsed), 1),
        }
    }

    # Write output GeoJSON
    os.makedirs(os.path.dirname(os.path.abspath(output_geojson_path)), exist_ok=True)
    out_geojson = {
        "type": "FeatureCollection",
        "name": "OpenAlbedo_Bhubaneswar_Enriched",
        "features": evaluated_features
    }
    with open(output_geojson_path, "w", encoding="utf-8") as f:
        json.dump(out_geojson, f, indent=2)
    print(f"[+] Saved enriched GeoJSON to: {output_geojson_path}")

    # Write summary JSON
    os.makedirs(os.path.dirname(os.path.abspath(output_summary_path)), exist_ok=True)
    with open(output_summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"[+] Saved municipal scenario analytics to: {output_summary_path}")

    print("=" * 70)
    print(f" BATCH RUN COMPLETE: {total_buildings:,} buildings evaluated successfully.")
    print(f" Scenario I Citywide Cooling: -{scen1_cooling_delta:.3f} °C")
    print(f" Scenario II Top 10% Area Cooling: -{scen2_cooling_delta:.3f} °C")
    print(f" Scenario III Equity Slum Cooling: -{scen3_cooling_delta:.3f} °C")
    print("=" * 70)


def main():
    parser = argparse.ArgumentParser(description="OpenAlbedo Batch Municipal Processor")
    parser.add_argument(
        "--input",
        default="openalbedo/web/static/js/bhubaneswar_data.js",
        help="Path to input GeoJSON or JS dataset",
    )
    parser.add_argument(
        "--output-geojson",
        default="data/bhubaneswar_processed.geojson",
        help="Output path for enriched GeoJSON",
    )
    parser.add_argument(
        "--output-summary",
        default="data/bhubaneswar_summary.json",
        help="Output path for municipal summary JSON",
    )

    parser.add_argument(
        "--city-area-m2",
        type=float,
        default=50000.0, # Neighborhood testbed default (50,000 m2); set to 135,000,000 for full municipality
        help="Total urban area in square meters for Delta T citywide cooling formula",
    )

    args = parser.parse_args()

    # If JS file passed, convert/extract clean GeoJSON for ingestion
    input_path = args.input
    temp_geojson_path = "openalbedo/web/static/js/temp_input.geojson"

    if input_path.endswith(".js"):
        with open(input_path, "r", encoding="utf-8") as f:
            content = f.read()
        # Strip JS header "const BHUBANESWAR_BUILDINGS = " and trailing ";"
        json_start = content.find("{")
        json_end = content.rfind("}") + 1
        clean_json_str = content[json_start:json_end]
        with open(temp_geojson_path, "w", encoding="utf-8") as f:
            f.write(clean_json_str)
        input_path = temp_geojson_path

    run_batch_simulation(
        input_geojson_path=input_path,
        output_geojson_path=args.output_geojson,
        output_summary_path=args.output_summary,
        city_area_m2=args.city_area_m2,
    )

    # Clean up temp file
    if os.path.exists(temp_geojson_path):
        os.remove(temp_geojson_path)


if __name__ == "__main__":
    main()
