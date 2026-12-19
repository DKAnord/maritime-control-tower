"""Static seeded scenario tables for the balanced global 42-container multi-carrier fleet."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from container_tracker.models.dcsa import TelemetryMode
from container_tracker.models.domain import LaneStdLT, RouteRegime

REFERENCE_NOW_UTC = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)

OWNER_PREFIXES: dict[str, str] = {
    "MAEU": "MSKU",
    "HLAG": "HLXU",
    "HLCU": "HLXU",
    "MSCU": "MSCU",
    "CMDU": "CMAU",
    "ONEY": "ONEU",
    "COSU": "CSNU",
}

# Authentic Maersk / Hamburg Sud ISO 6346 owner prefixes cycled across MAEU boxes
MAERSK_OWNER_PREFIXES: tuple[str, ...] = ("MSKU", "MRKU", "MAEU", "SUDU")

# 14 synthetic vessels totaling 42 containers across 6 global carriers:
#   MAEU: 3v / 8 CTN (19.0%) | MSCU: 3v / 8 CTN (19.0%) | CMDU: 2v / 7 CTN (16.7%)
#   HLCU: 2v / 7 CTN (16.7%) | ONEY: 2v / 6 CTN (14.3%) | COSU: 2v / 6 CTN (14.3%)
VESSEL_SPECS: list[dict] = [
    # 1. CNSHA -> NLRTM via SGSIN (CAPE reroute, LAGGING +9.8d vs Suez ERP plan)
    {"imo6": "981201", "name": "MV NORDIC HORIZON-SIM", "scac": "MAEU", "pol": "CNSHA", "pod": "NLRTM",
     "regime": RouteRegime.CAPE, "design_kn": 18.0, "sog_kn": 15.8, "exp_kn": 17.4, "cog": 323.3,
     "lat": -21.31, "lon": 7.05, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.4, "n_ctn": 3,
     "days_sailed": 19.5, "sys_days": 32.0, "car_delta": 11.5, "tz": "Europe/Amsterdam",
     "tag": "cape_reroute", "ts": ["SGSIN"], "dc_code": "NL-RANDSTAD-DC", "dc_offset": 5.5,
     "commodity": "Consumer Electronics"},
    # 2. CNYTN -> DEHAM via SGSIN/MAPTM (SUEZ, FASTER -2.4d ahead of pace)
    {"imo6": "981202", "name": "MV MEDITERRANEAN STAR-SIM", "scac": "MSCU", "pol": "CNYTN", "pod": "DEHAM",
     "regime": RouteRegime.SUEZ, "design_kn": 19.4, "sog_kn": 19.6, "exp_kn": 17.2, "cog": 291.4,
     "lat": 33.69, "lon": 26.48, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.3, "n_ctn": 3,
     "days_sailed": 16.6, "sys_days": 32.5, "car_delta": -2.2, "tz": "Europe/Berlin",
     "tag": "faster", "ts": ["SGSIN", "MAPTM"], "dc_code": "DE-NORTH-DC", "dc_offset": 6.0,
     "commodity": "Precision Machinery"},
    # 3. INNSA -> GBFXT via OMSLL/MAPTM (CAPE, SILENT SLIP #1 — slow steaming off South Africa)
    {"imo6": "981203", "name": "MV THAMES TRADER-SIM", "scac": "CMDU", "pol": "INNSA", "pod": "GBFXT",
     "regime": RouteRegime.CAPE, "design_kn": 17.2, "sog_kn": 12.6, "exp_kn": 17.2, "cog": 270.0,
     "lat": -35.00, "lon": 19.71, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.8, "n_ctn": 4,
     "days_sailed": 11.0, "sys_days": 30.0, "car_delta": 0.4, "tz": "Europe/London",
     "tag": "silent_slip", "ts": ["OMSLL", "MAPTM"], "dc_code": "UK-MIDLANDS-DC", "dc_offset": 6.2,
     "force_dc_scope": True, "commodity": "Home & Living Goods"},
    # 4. VNSGN -> USLAX (DIRECT Trans-Pacific, SLOWER +2.8d)
    {"imo6": "981204", "name": "MV PACIFIC MERIDIAN-SIM", "scac": "ONEY", "pol": "VNSGN", "pod": "USLAX",
     "regime": RouteRegime.DIRECT, "design_kn": 17.4, "sog_kn": 14.3, "exp_kn": 17.0, "cog": 65.1,
     "lat": 45.61, "lon": 166.49, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.5, "n_ctn": 3,
     "days_sailed": 9.3, "sys_days": 20.5, "car_delta": 2.8, "tz": "America/Los_Angeles",
     "tag": "slower", "ts": [], "dc_code": "US-INLAND-DC", "dc_offset": 6.8,
     "commodity": "Athletic Footwear"},
    # 5. KRPUS -> USNYC via PABLB (PANAMA, TIGHT T/S 14h margin)
    {"imo6": "981205", "name": "MV HUDSON EXPRESS-SIM", "scac": "HLCU", "pol": "KRPUS", "pod": "USNYC",
     "regime": RouteRegime.PANAMA, "design_kn": 17.6, "sog_kn": 14.9, "exp_kn": 17.0, "cog": 115.6,
     "lat": 14.37, "lon": -97.20, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.3, "n_ctn": 4,
     "days_sailed": 17.0, "sys_days": 27.5, "car_delta": 1.8, "tz": "America/New_York",
     "tag": "tight_ts", "ts": ["PABLB"], "dc_code": "US-EAST-DC", "dc_offset": 6.0,
     "commodity": "Automotive Components"},
    # 6. SGSIN -> SEGOT via NLRTM (CAPE, ON PACE)
    {"imo6": "981206", "name": "MV KATTEGAT BRIDGE-SIM", "scac": "COSU", "pol": "SGSIN", "pod": "SEGOT",
     "regime": RouteRegime.CAPE, "design_kn": 17.6, "sog_kn": 17.4, "exp_kn": 17.0, "cog": 321.6,
     "lat": -8.27, "lon": -3.39, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.4, "n_ctn": 3,
     "days_sailed": 18.7, "sys_days": 34.0, "car_delta": 0.1, "tz": "Europe/Stockholm",
     "tag": "on_pace", "ts": ["NLRTM"], "dc_code": "SE-WEST-DC", "dc_offset": 6.2,
     "force_dc_scope": True, "commodity": "CleanTech Hardware"},
    # 7. MYTPP -> DKAAR (SUEZ, Aarhus 40RF Combined D&D cliff burning live $450+)
    {"imo6": "981207", "name": "MV AARHUS SHUTTLE-SIM", "scac": "MAEU", "pol": "MYTPP", "pod": "DKAAR",
     "regime": RouteRegime.SUEZ, "design_kn": 18.8, "sog_kn": 0.0, "exp_kn": 17.5, "cog": 0.0,
     "lat": 56.16, "lon": 10.25, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.1, "n_ctn": 3,
     "days_sailed": 31.0, "sys_days": 25.0, "car_delta": 0.4, "tz": "Europe/Copenhagen",
     "tag": "dnd_cliff", "ts": [], "dc_code": "DK-AARHUS-DC", "dc_offset": 6.5,
     "commodity": "Cold-Chain Specialty"},
    # 8. TRIZM -> BEANR via MAPTM (DIRECT Med nearshore, FASTER -1.8d)
    {"imo6": "981208", "name": "MV AEGEAN RUNNER-SIM", "scac": "HLCU", "pol": "TRIZM", "pod": "BEANR",
     "regime": RouteRegime.DIRECT, "design_kn": 19.2, "sog_kn": 19.4, "exp_kn": 17.0, "cog": 266.6,
     "lat": 35.95, "lon": -5.66, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.2, "n_ctn": 3,
     "days_sailed": 4.1, "sys_days": 12.8, "car_delta": -2.0, "tz": "Europe/Brussels",
     "tag": "faster", "ts": ["MAPTM"], "dc_code": "BE-FLANDERS-DC", "dc_offset": 5.5,
     "commodity": "Apparel & Textiles"},
    # 9. CNSHA -> NLRTM via SGSIN/MAPTM (SUEZ, SILENT SLIP #2 — Red Sea slow steam)
    {"imo6": "981209", "name": "MV EUROPA VOYAGER-SIM", "scac": "MSCU", "pol": "CNSHA", "pod": "NLRTM",
     "regime": RouteRegime.SUEZ, "design_kn": 17.4, "sog_kn": 12.8, "exp_kn": 17.4, "cog": 328.1,
     "lat": 18.03, "lon": 40.39, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.7, "n_ctn": 3,
     "days_sailed": 15.2, "sys_days": 30.0, "car_delta": 0.2, "tz": "Europe/Amsterdam",
     "tag": "silent_slip", "ts": ["SGSIN", "MAPTM"], "dc_code": "NL-SOUTH-DC", "dc_offset": 5.5,
     "commodity": "Medical Devices"},
    # 10. CNYTN -> DEHAM via MYTPP (CAPE, STALE/DARK South Indian Ocean AIS 96h old)
    {"imo6": "981210", "name": "MV ELBE PIONEER-SIM", "scac": "COSU", "pol": "CNYTN", "pod": "DEHAM",
     "regime": RouteRegime.CAPE, "design_kn": 17.2, "sog_kn": 15.0, "exp_kn": 16.8, "cog": 262.6,
     "lat": -33.68, "lon": 38.65, "mode": TelemetryMode.STALE_DARK, "age_h": 96.0, "n_ctn": 3,
     "days_sailed": 14.7, "sys_days": 36.0, "car_delta": 3.0, "tz": "Europe/Berlin",
     "tag": "stale_dark", "ts": ["MYTPP"], "dc_code": "DE-BAVARIA-DC", "dc_offset": 6.5,
     "commodity": "Solar Inverters"},
    # 11. KRPUS -> USNYC via PAMIT (PANAMA, ON PACE)
    {"imo6": "981211", "name": "MV ATLANTIC CREST-SIM", "scac": "ONEY", "pol": "KRPUS", "pod": "USNYC",
     "regime": RouteRegime.PANAMA, "design_kn": 17.6, "sog_kn": 17.2, "exp_kn": 17.0, "cog": 123.1,
     "lat": 34.07, "lon": -127.07, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.4, "n_ctn": 3,
     "days_sailed": 12.0, "sys_days": 29.0, "car_delta": 0.1, "tz": "America/New_York",
     "tag": "on_pace", "ts": ["PAMIT"], "dc_code": "US-NORTHEAST-DC", "dc_offset": 6.0,
     "commodity": "Battery Modules"},
    # 12. VNSGN -> USLAX (DIRECT Trans-Pacific, FASTER -2.1d)
    {"imo6": "981212", "name": "MV SIERRA BREEZE-SIM", "scac": "CMDU", "pol": "VNSGN", "pod": "USLAX",
     "regime": RouteRegime.DIRECT, "design_kn": 19.6, "sog_kn": 19.8, "exp_kn": 17.4, "cog": 101.9,
     "lat": 50.74, "lon": -165.56, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.3, "n_ctn": 3,
     "days_sailed": 11.9, "sys_days": 20.5, "car_delta": -2.1, "tz": "America/Los_Angeles",
     "tag": "faster", "ts": [], "dc_code": "US-WEST-DC", "dc_offset": 6.0,
     "commodity": "Furniture & Decor"},
    # 13. TRIZM -> BEANR via MAPTM (DIRECT Med nearshore, ON PACE)
    {"imo6": "981213", "name": "MV SCHELDT CLIPPER-SIM", "scac": "MAEU", "pol": "TRIZM", "pod": "BEANR",
     "regime": RouteRegime.DIRECT, "design_kn": 17.6, "sog_kn": 17.5, "exp_kn": 17.2, "cog": 352.7,
     "lat": 38.29, "lon": -9.56, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 0.4, "n_ctn": 2,
     "days_sailed": 5.0, "sys_days": 10.6, "car_delta": -0.1, "tz": "Europe/Brussels",
     "tag": "on_pace", "ts": ["MAPTM"], "dc_code": "BE-ANTWERP-DC", "dc_offset": 5.5,
     "commodity": "Specialty Chemicals"},
    # 14. MYTPP -> DKFRC via DEBRV feeder (CAPE, SILENT SLIP #3 — Indian Ocean slow steam)
    {"imo6": "981214", "name": "MV JUTLAND FEEDER-SIM", "scac": "MSCU", "pol": "MYTPP", "pod": "DKFRC",
     "regime": RouteRegime.CAPE, "design_kn": 17.2, "sog_kn": 12.6, "exp_kn": 17.2, "cog": 260.5,
     "lat": -33.36, "lon": 41.21, "mode": TelemetryMode.LIVE_COASTAL_AIS, "age_h": 1.1, "n_ctn": 2,
     "days_sailed": 10.8, "sys_days": 34.5, "car_delta": 0.3, "tz": "Europe/Copenhagen",
     "tag": "silent_slip", "ts": ["DEBRV"], "dc_code": "DK-TRIANGLE-DC", "dc_offset": 5.0,
     "commodity": "Retail Seasonal"},
]

# Historical completed-shipment strata totaling exactly 120 records across 11 global strata
# Preserves all 4 quadrants + n=3 INSUFFICIENT_DATA guard + Suez vs Cape stratification
HISTORY_STRATA: list[tuple] = [
    # (pol, pod, scac, regime, n, mean_days, std_days, std_op, ts_prob, roll_prob, dnd_prob)
    ("CNSHA", "NLRTM", "MAEU", RouteRegime.CAPE, 14, 42.6, 1.8, 36.0, 0.35, 0.08, 0.16),
    ("CNSHA", "NLRTM", "MSCU", RouteRegime.SUEZ, 12, 31.2, 1.2, 32.0, 0.25, 0.04, 0.08),
    ("CNYTN", "DEHAM", "MSCU", RouteRegime.SUEZ, 12, 29.8, 1.1, 31.0, 0.22, 0.03, 0.07),
    ("CNYTN", "DEHAM", "COSU", RouteRegime.CAPE, 12, 41.8, 5.2, 36.5, 0.90, 0.30, 0.26),
    ("INNSA", "GBFXT", "CMDU", RouteRegime.CAPE, 12, 33.4, 4.4, 32.5, 0.85, 0.24, 0.22),
    ("VNSGN", "USLAX", "ONEY", RouteRegime.DIRECT, 11, 20.5, 1.4, 21.0, 0.15, 0.02, 0.06),
    ("KRPUS", "USNYC", "HLCU", RouteRegime.PANAMA, 12, 29.4, 4.8, 28.0, 0.75, 0.28, 0.24),
    ("SGSIN", "SEGOT", "COSU", RouteRegime.CAPE, 10, 40.1, 1.6, 39.5, 0.65, 0.12, 0.12),
    ("MYTPP", "DKAAR", "MAEU", RouteRegime.SUEZ, 12, 28.4, 1.3, 30.0, 0.20, 0.04, 0.09),
    ("TRIZM", "BEANR", "HLCU", RouteRegime.DIRECT, 10, 9.8, 0.8, 11.0, 0.12, 0.02, 0.04),
    ("TRIZM", "BEANR", "MAEU", RouteRegime.DIRECT, 3, 13.4, 1.9, 11.5, 0.10, 0.00, 0.00),
]


def build_default_std_lts() -> list[LaneStdLT]:
    """Return ERP Standard Lead-Time baselines across global multi-carrier trade lanes."""
    specs = [
        ("CNSHA", "NLRTM", "MAEU", RouteRegime.CAPE, 36.0, 4.5, 4.2, 3.0),
        ("CNSHA", "NLRTM", "MSCU", RouteRegime.SUEZ, 32.0, 3.5, 4.2, 3.0),
        ("CNSHA", "NLRTM", "MAEU", RouteRegime.SUEZ, 29.0, 3.5, 4.2, 3.0),
        ("CNYTN", "DEHAM", "MSCU", RouteRegime.SUEZ, 31.0, 3.5, 4.1, 3.0),
        ("CNYTN", "DEHAM", "COSU", RouteRegime.CAPE, 36.5, 4.5, 4.1, 3.0),
        ("INNSA", "GBFXT", "CMDU", RouteRegime.CAPE, 32.5, 4.0, 4.5, 3.0),
        ("INNSA", "GBFXT", "CMDU", RouteRegime.SUEZ, 22.0, 3.5, 4.5, 3.0),
        ("VNSGN", "USLAX", "ONEY", RouteRegime.DIRECT, 21.0, 3.0, 4.6, 3.0),
        ("VNSGN", "USLAX", "CMDU", RouteRegime.DIRECT, 20.5, 3.0, 4.6, 3.0),
        ("KRPUS", "USNYC", "HLCU", RouteRegime.PANAMA, 28.0, 4.0, 4.7, 3.0),
        ("KRPUS", "USNYC", "ONEY", RouteRegime.PANAMA, 27.5, 4.0, 4.7, 3.0),
        ("SGSIN", "SEGOT", "COSU", RouteRegime.CAPE, 39.5, 4.5, 3.4, 3.0),
        ("MYTPP", "DKAAR", "MAEU", RouteRegime.SUEZ, 30.0, 3.5, 3.5, 3.0),
        ("MYTPP", "DKAAR", "MAEU", RouteRegime.CAPE, 38.0, 4.5, 3.5, 3.0),
        ("MYTPP", "DKFRC", "MSCU", RouteRegime.CAPE, 37.5, 4.5, 3.1, 3.0),
        ("TRIZM", "BEANR", "HLCU", RouteRegime.DIRECT, 11.0, 2.5, 4.3, 3.0),
        ("TRIZM", "BEANR", "MAEU", RouteRegime.DIRECT, 11.5, 2.5, 4.3, 3.0),
        ("PKKHI", "DKAAR", "MAEU", RouteRegime.CAPE, 24.5, 4.0, 3.5, 3.0),
        ("BDCGP", "DKFRC", "MAEU", RouteRegime.CAPE, 34.5, 4.5, 2.0, 3.0),
    ]
    return [
        LaneStdLT(
            pol_locode=pol,
            pod_locode=pod,
            carrier_scac=scac,
            route_regime=regime,
            std_lt_op_days=op,
            std_lt_buf_days=buf,
            pod_dwell_days=dwell,
            inland_dray_days=dray,
            effective_from=REFERENCE_NOW_UTC.date() - timedelta(days=90),
        )
        for pol, pod, scac, regime, op, buf, dwell, dray in specs
    ]
