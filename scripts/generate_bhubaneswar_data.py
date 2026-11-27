"""
Generates high-fidelity Bhubaneswar GeoJSON 3D building dataset for OpenAlbedo Web Dashboard.
Produces: openalbedo/web/static/js/bhubaneswar_data.js
"""

import os
import sys
sys.path.insert(0, os.path.abspath("."))

import json
import math
from typing import List, Dict, Any
from openalbedo.core.crims import simulate_building_thermodynamics
from openalbedo.core.geometry import calculate_sky_view_factor, evaluate_canyon_intervention_safety
from openalbedo.models.cnn import RooftopMaterial, MATERIAL_PRIORS
from openalbedo.engine.policy import screen_municipal_intervention


def generate_bhubaneswar_dataset():
    # Base center: Janpath & Master Canteen / Saheed Nagar area (20.296 N, 85.836 E)
    center_lon = 85.8360
    center_lat = 20.2960

    buildings_meta = [
        # --- SCENARIO 2: VULNERABLE SLUMS / INFORMAL (Tin / Corrugated Metal Roofs) ---
        {"name": "Salia Sahi Slum Shanty Cluster 1", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.18, "h": 2.6, "w": 6.0, "dx": -0.012, "dy": 0.015, "w_m": 8, "l_m": 12},
        {"name": "Salia Sahi Slum Shanty Cluster 2", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.17, "h": 2.8, "w": 5.5, "dx": -0.011, "dy": 0.016, "w_m": 9, "l_m": 11},
        {"name": "Salia Sahi Informal Workshop", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.19, "h": 3.2, "w": 7.0, "dx": -0.013, "dy": 0.017, "w_m": 10, "l_m": 14},
        {"name": "Saheed Nagar Slum Cluster A1", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.16, "h": 2.6, "w": 5.0, "dx": 0.008, "dy": 0.005, "w_m": 7, "l_m": 10},
        {"name": "Saheed Nagar Slum Cluster A2", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.18, "h": 2.7, "w": 5.5, "dx": 0.009, "dy": 0.006, "w_m": 8, "l_m": 12},
        {"name": "Master Canteen Railway Slum Huts", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.17, "h": 2.5, "w": 4.5, "dx": -0.002, "dy": -0.008, "w_m": 7, "l_m": 10},
        {"name": "Unit-3 Informal Transit Colony", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.20, "h": 3.0, "w": 6.5, "dx": -0.006, "dy": -0.002, "w_m": 10, "l_m": 15},
        {"name": "Rasulgarh Informal Shanty 4", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.18, "h": 2.8, "w": 5.8, "dx": 0.016, "dy": 0.012, "w_m": 8, "l_m": 13},
        {"name": "Nayapalli Behera Sahi Slum", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.17, "h": 2.6, "w": 5.0, "dx": -0.018, "dy": 0.008, "w_m": 8, "l_m": 11},
        {"name": "Bhubaneswar Station Colony Tin Dwellings", "typology": "Slum/Informal", "scenario": 2, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.19, "h": 2.9, "w": 6.0, "dx": 0.001, "dy": -0.011, "w_m": 9, "l_m": 14},

        # --- SCENARIO 1: CRITICAL SOCIAL INFRASTRUCTURE (Schools & Hospitals) ---
        {"name": "Capital Hospital Emergency Ward", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 8.5, "w": 18.0, "dx": -0.014, "dy": -0.006, "w_m": 24, "l_m": 38},
        {"name": "Capital Hospital Pediatric Pavilion", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.24, "h": 7.0, "w": 16.0, "dx": -0.015, "dy": -0.004, "w_m": 20, "l_m": 32},
        {"name": "Nayapalli Govt Girls High School", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.21, "h": 6.8, "w": 14.0, "dx": -0.016, "dy": 0.011, "w_m": 18, "l_m": 30},
        {"name": "Nayapalli Primary School Wing B", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 5.5, "w": 12.0, "dx": -0.017, "dy": 0.012, "w_m": 15, "l_m": 26},
        {"name": "Unit-9 Boys High School", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.20, "h": 9.2, "w": 16.0, "dx": -0.008, "dy": 0.007, "w_m": 22, "l_m": 35},
        {"name": "Saheed Nagar Govt Community Health Clinic", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.25, "h": 7.5, "w": 14.0, "dx": 0.007, "dy": 0.008, "w_m": 16, "l_m": 24},
        {"name": "Bhubaneswar Urban Leprosy Center", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 6.0, "w": 12.0, "dx": -0.005, "dy": -0.014, "w_m": 15, "l_m": 22},
        {"name": "Kharavela Nagar Municipal Dispensary", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 6.5, "w": 15.0, "dx": 0.004, "dy": -0.004, "w_m": 16, "l_m": 25},
        {"name": "DAV Public School Unit-8 Campus", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.26, "h": 11.5, "w": 20.0, "dx": -0.012, "dy": 0.002, "w_m": 28, "l_m": 45},
        {"name": "Regional Spinal Injury Centre", "typology": "School/Hospital", "scenario": 1, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.24, "h": 10.0, "w": 18.0, "dx": -0.013, "dy": -0.009, "w_m": 22, "l_m": 36},

        # --- SCENARIO 3: COMMERCIAL & PUBLIC BUILDINGS (Flat Concrete & Warehouses) ---
        {"name": "Janpath Mega Mall & Multiplex", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.24, "h": 18.5, "w": 28.0, "dx": 0.003, "dy": 0.002, "w_m": 35, "l_m": 60},
        {"name": "Fortune Towers Block A (Infocity)", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.25, "h": 34.0, "w": 32.0, "dx": -0.019, "dy": 0.024, "w_m": 32, "l_m": 48},
        {"name": "Fortune Towers Block B (Tech Hub)", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.26, "h": 32.0, "w": 30.0, "dx": -0.018, "dy": 0.025, "w_m": 30, "l_m": 44},
        {"name": "BMC Bhawani Mall Saheed Nagar", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 22.0, "w": 24.0, "dx": 0.006, "dy": 0.004, "w_m": 28, "l_m": 50},
        {"name": "State Bank of India Zonal HQ", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 24.0, "w": 22.0, "dx": 0.001, "dy": -0.003, "w_m": 25, "l_m": 35},
        {"name": "OCAC Tower Information Center", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.25, "h": 28.0, "w": 26.0, "dx": -0.009, "dy": 0.018, "w_m": 26, "l_m": 38},
        {"name": "IDCO Telecom Bhavan", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 20.0, "w": 20.0, "dx": 0.005, "dy": 0.011, "w_m": 24, "l_m": 36},
        {"name": "Odisha State Housing Board Office", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.21, "h": 16.0, "w": 18.0, "dx": 0.002, "dy": -0.006, "w_m": 20, "l_m": 30},
        {"name": "Nayapalli Commercial Complex", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.24, "h": 19.0, "w": 22.0, "dx": -0.014, "dy": 0.014, "w_m": 22, "l_m": 34},
        {"name": "Mancheswar Central Logistics Warehouse", "typology": "Commercial/Office", "scenario": 3, "mat": RooftopMaterial.CORRUGATED_METAL, "alb": 0.22, "h": 9.0, "w": 22.0, "dx": 0.018, "dy": 0.022, "w_m": 36, "l_m": 65},

        # --- DEEP STREET CANYONS (High Aspect Ratio: SVF < 0.35, Heat Entrapment Gated) ---
        {"name": "Janpath Old Alley Canyon Tower 1", "typology": "Commercial/Office", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.21, "h": 32.0, "w": 10.0, "dx": 0.004, "dy": -0.001, "w_m": 18, "l_m": 24}, # SVF = cos(atan(64/10)) = 0.154 < 0.35
        {"name": "Janpath Old Alley Canyon Tower 2", "typology": "Commercial/Office", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 28.0, "w": 9.0, "dx": 0.005, "dy": -0.001, "w_m": 16, "l_m": 22}, # SVF = 0.158 < 0.35
        {"name": "Bapuji Nagar Narrow Market Tower", "typology": "Commercial/Office", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.20, "h": 24.0, "w": 8.0, "dx": -0.001, "dy": -0.005, "w_m": 15, "l_m": 20}, # SVF = 0.164 < 0.35
        {"name": "Ashok Nagar Commercial Alley", "typology": "Commercial/Office", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 26.0, "w": 8.5, "dx": 0.001, "dy": -0.007, "w_m": 16, "l_m": 22}, # SVF = 0.161 < 0.35

        # --- RESIDENTIAL COLONIES (Concrete & Clay Tile) ---
        {"name": "Saheed Nagar Block 1 Duplexes", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.CLAY_TILE, "alb": 0.26, "h": 7.0, "w": 12.0, "dx": 0.007, "dy": 0.003, "w_m": 14, "l_m": 18},
        {"name": "Saheed Nagar Block 2 Rowhouses", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.CLAY_TILE, "alb": 0.25, "h": 6.8, "w": 11.0, "dx": 0.008, "dy": 0.002, "w_m": 13, "l_m": 17},
        {"name": "Unit-9 Govt Staff Quarters B1", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 12.0, "w": 15.0, "dx": -0.007, "dy": 0.005, "w_m": 18, "l_m": 28},
        {"name": "Unit-9 Govt Staff Quarters B2", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.21, "h": 12.0, "w": 15.0, "dx": -0.006, "dy": 0.006, "w_m": 18, "l_m": 28},
        {"name": "Nayapalli Residential Villa Complex", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.CLAY_TILE, "alb": 0.28, "h": 7.5, "w": 14.0, "dx": -0.015, "dy": 0.010, "w_m": 16, "l_m": 20},
        {"name": "Kharavela Nagar Apartment Block", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.23, "h": 15.0, "w": 16.0, "dx": 0.003, "dy": -0.005, "w_m": 20, "l_m": 26},
        {"name": "Jayadev Vihar Heights Tower A", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.24, "h": 25.0, "w": 20.0, "dx": -0.010, "dy": 0.015, "w_m": 24, "l_m": 30},
        {"name": "Jayadev Vihar Heights Tower B", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.25, "h": 25.0, "w": 20.0, "dx": -0.009, "dy": 0.016, "w_m": 24, "l_m": 30},
        {"name": "IRC Village Cooperative Housing", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.REINFORCED_CONCRETE, "alb": 0.22, "h": 14.0, "w": 16.0, "dx": -0.017, "dy": 0.016, "w_m": 19, "l_m": 27},
        {"name": "Surya Nagar Traditional Tile Bungalow", "typology": "Residential", "scenario": "General", "mat": RooftopMaterial.CLAY_TILE, "alb": 0.27, "h": 6.2, "w": 14.0, "dx": -0.005, "dy": -0.010, "w_m": 15, "l_m": 19},

        # --- LIVING GREEN ROOFS & COOL ROOF RETROFITS (Protected & Pre-Cooled) ---
        {"name": "CSIR-IMMT Green Roof Research Demo", "typology": "Green Roof Demo", "scenario": "General", "mat": RooftopMaterial.GREEN_ROOF, "alb": 0.20, "h": 9.0, "w": 24.0, "dx": -0.011, "dy": 0.021, "w_m": 24, "l_m": 35},
        {"name": "Bhubaneswar Smart City Eco-Pavilion", "typology": "Green Roof Demo", "scenario": "General", "mat": RooftopMaterial.GREEN_ROOF, "alb": 0.19, "h": 8.0, "w": 22.0, "dx": -0.004, "dy": 0.009, "w_m": 20, "l_m": 28},
        {"name": "IIT Bhubaneswar City Incubation Hub", "typology": "Modern Lab/Cool Roof", "scenario": "General", "mat": RooftopMaterial.COOL_MEMBRANE, "alb": 0.74, "h": 14.0, "w": 22.0, "dx": -0.015, "dy": 0.026, "w_m": 26, "l_m": 38},
        {"name": "Bio-Tech Park Cold Chain Lab", "typology": "Modern Lab/Cool Roof", "scenario": "General", "mat": RooftopMaterial.COOL_MEMBRANE, "alb": 0.76, "h": 11.0, "w": 20.0, "dx": -0.016, "dy": 0.027, "w_m": 25, "l_m": 36},
        {"name": "Utkal University Botanical Greenhouse", "typology": "Green Roof Demo", "scenario": "General", "mat": RooftopMaterial.GREEN_ROOF, "alb": 0.21, "h": 6.5, "w": 25.0, "dx": 0.012, "dy": 0.017, "w_m": 22, "l_m": 32},
        {"name": "Infocity Green Terrace Demonstration", "typology": "Green Roof Demo", "scenario": "General", "mat": RooftopMaterial.GREEN_ROOF, "alb": 0.20, "h": 16.0, "w": 28.0, "dx": -0.017, "dy": 0.023, "w_m": 26, "l_m": 34},
    ]

    # Bhubaneswar May Heatwave benchmark meteorological inputs
    t_amb = 41.5
    rh_amb = 55.0
    i_solar = 920.0
    cos_theta_z = 0.94

    features = []

    # 1 deg latitude ≈ 111,000 m; 1 deg longitude ≈ 104,000 m at 20 deg N
    m_per_deg_lat = 111000.0
    m_per_deg_lon = 104000.0

    for idx, b in enumerate(buildings_meta, start=1):
        building_id = f"BBSR_{idx:03d}"
        mat_enum = b["mat"]
        prior = MATERIAL_PRIORS[mat_enum]

        # Geometry
        h = b["h"]
        w_street = b["w"]
        svf = calculate_sky_view_factor(h, w_street)
        canyon_check = evaluate_canyon_intervention_safety(h, w_street)

        # Roof dimensions
        w_m = b["w_m"]
        l_m = b["l_m"]
        area_m2 = float(w_m * l_m)

        # Baseline physical simulation
        u_mat = prior.u_mat
        alb_base = b["alb"]
        crims_base = simulate_building_thermodynamics(
            albedo=alb_base,
            u_mat=u_mat,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=i_solar,
            cos_theta_z=cos_theta_z,
            a_roof=area_m2,
            height=min(3.5, h),
            svf=svf,
        )

        # Cooled simulation
        # If cool membrane already: maintain
        # If green roof: protect
        # If canyon: caution
        # Otherwise: target albedo 0.72
        if mat_enum == RooftopMaterial.COOL_MEMBRANE:
            alb_cool = alb_base
        elif mat_enum == RooftopMaterial.GREEN_ROOF:
            alb_cool = alb_base
        else:
            alb_cool = 0.72

        crims_cool = simulate_building_thermodynamics(
            albedo=alb_cool,
            u_mat=u_mat,
            t_amb=t_amb,
            rh_amb=rh_amb,
            i_solar=i_solar,
            cos_theta_z=cos_theta_z,
            a_roof=area_m2,
            height=min(3.5, h),
            svf=svf,
        )

        policy = screen_municipal_intervention(
            building_id=building_id,
            material=mat_enum,
            building_height_m=h,
            street_width_m=w_street,
            current_albedo=alb_base,
        )

        # Build Polygon around center + dx, dy
        b_lon = center_lon + b["dx"]
        b_lat = center_lat + b["dy"]

        half_w_deg = (w_m / 2.0) / m_per_deg_lon
        half_l_deg = (l_m / 2.0) / m_per_deg_lat

        coords = [
            [round(b_lon - half_w_deg, 6), round(b_lat - half_l_deg, 6)],
            [round(b_lon + half_w_deg, 6), round(b_lat - half_l_deg, 6)],
            [round(b_lon + half_w_deg, 6), round(b_lat + half_l_deg, 6)],
            [round(b_lon - half_w_deg, 6), round(b_lat + half_l_deg, 6)],
            [round(b_lon - half_w_deg, 6), round(b_lat - half_l_deg, 6)],
        ]

        feature = {
            "type": "Feature",
            "id": building_id,
            "geometry": {
                "type": "Polygon",
                "coordinates": [coords]
            },
            "properties": {
                "building_id": building_id,
                "name": b["name"],
                "typology": b["typology"],
                "scenario": b["scenario"],
                "material": mat_enum.value,
                "u_mat": round(u_mat, 2),
                "height_m": round(h, 1),
                "street_width_m": round(w_street, 1),
                "svf": round(svf, 3),
                "is_canyon_gated": not canyon_check.is_open_sky,
                "area_m2": round(area_m2, 1),
                "albedo_base": round(alb_base, 3),
                "albedo_cool": round(alb_cool, 3),
                "t_in_base": round(crims_base.t_in, 1),
                "rh_in_base": round(crims_base.rh_in, 1),
                "t_wb_base": round(crims_base.t_wb_in, 1),
                "delta_wb_in_base": round(crims_base.delta_t_wb_in, 1),
                "t_in_cool": round(crims_cool.t_in, 1),
                "rh_in_cool": round(crims_cool.rh_in, 1),
                "t_wb_cool": round(crims_cool.t_wb_in, 1),
                "delta_wb_in_cool": round(crims_cool.delta_t_wb_in, 1),
                "relief_t_in": round(crims_base.t_in - crims_cool.t_in, 1),
                "relief_t_wb": round(crims_base.t_wb_in - crims_cool.t_wb_in, 1),
                "exceedance_base": crims_base.t_wb_in > 32.0,
                "exceedance_cool": crims_cool.t_wb_in > 32.0,
                "action_type": policy.policy_action,
                "recommended_intervention": policy.approved_coating,
                "action_rationale": policy.rationale,
            }
        }
        features.append(feature)

    geojson_data = {
        "type": "FeatureCollection",
        "name": "Bhubaneswar_Microclimate_Testbed",
        "crs": {
            "type": "name",
            "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}
        },
        "features": features
    }

    # Write JS file
    output_js_path = "openalbedo/web/static/js/bhubaneswar_data.js"
    os.makedirs(os.path.dirname(output_js_path), exist_ok=True)
    with open(output_js_path, "w", encoding="utf-8") as f:
        f.write("/* OpenAlbedo Bhubaneswar 50-Building Testbed Dataset */\n")
        f.write("/* Generated with CRIMS Physics & Tier 2 Canyon Gating */\n")
        f.write("const BHUBANESWAR_BUILDINGS = ")
        f.write(json.dumps(geojson_data, indent=2))
        f.write(";\n")

    print(f"Successfully generated {len(features)} buildings to {output_js_path}")


if __name__ == "__main__":
    generate_bhubaneswar_dataset()
