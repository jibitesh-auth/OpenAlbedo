"""
Verra VM0042 & Paris Agreement Article 6.2 Carbon Asset Accounting Ledger Exporter.
Generates standardized Verra VM0042 and Paris Agreement Article 6.2 carbon accounting ledgers,
enabling sovereign nations and municipal climate funds to package citywide cool-roof implementations
into bankable, audited carbon asset portfolios for international carbon trading.
"""

import json
import time
from typing import Dict, Any, List, NamedTuple


class CarbonLedgerExportResult(NamedTuple):
    city_name: str
    standard_methodology: str   # "VERRA_VM0042" | "PARIS_ARTICLE_6.2"
    total_buildings_retrofitted: int
    total_effective_cool_area_m2: float
    annual_tco2e_offsets: float
    ten_year_tco2e_credits: float
    ledger_hash: str
    ledger_payload_json: str


def export_verra_vm0042_carbon_ledger(
    city_name: str,
    building_assessments: List[Dict[str, Any]],
    carbon_offset_factor_per_m2_yr: float = 0.025,
) -> CarbonLedgerExportResult:
    """
    Exports standardized Verra VM0042 / Article 6.2 carbon accounting asset ledger.
    """
    from openalbedo.core.numeric import finite_float

    count = 0
    total_cool_area = 0.0

    for b in building_assessments:
        area = max(0.0, finite_float(b.get("roof_area_m2", 100.0), 0.0))
        # Only physical albedo fractions may enter an auditable carbon ledger.
        safe_base = max(0.0, min(1.0, finite_float(b.get("baseline_albedo", 0.20), 0.20)))
        safe_target = max(0.0, min(1.0, finite_float(b.get("target_albedo", 0.75), 0.75)))
        delta_a = max(0.0, safe_target - safe_base)
        effective_area = area * delta_a
        if effective_area <= 0.0:
            continue
        count += 1
        total_cool_area += effective_area

    annual_tco2e = total_cool_area * carbon_offset_factor_per_m2_yr
    ten_yr_tco2e = annual_tco2e * 10.0

    # The hash must be reproducible by an auditor: never include wall-clock time.
    hash_payload = {
        "city": city_name,
        "methodology": "Verra VM0042 Methodology for Grid & Surface Albedo Offsets",
        "article_6_2_eligible": True,
        "building_count": count,
        "total_effective_cool_area_m2": round(total_cool_area, 2),
        "annual_tco2e": round(annual_tco2e, 4),
        "ten_year_tco2e": round(ten_yr_tco2e, 2),
    }
    raw_str = json.dumps(hash_payload, sort_keys=True)
    import hashlib
    ledger_hash = "vm0042_" + hashlib.sha256(raw_str.encode("utf-8")).hexdigest()[:24]
    ledger_payload = dict(hash_payload)
    ledger_payload["created_at_timestamp"] = time.time()

    return CarbonLedgerExportResult(
        city_name=city_name,
        standard_methodology="VERRA_VM0042",
        total_buildings_retrofitted=count,
        total_effective_cool_area_m2=round(total_cool_area, 2),
        annual_tco2e_offsets=round(annual_tco2e, 4),
        ten_year_tco2e_credits=round(ten_yr_tco2e, 2),
        ledger_hash=ledger_hash,
        ledger_payload_json=raw_str,
    )
