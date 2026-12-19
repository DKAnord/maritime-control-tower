"""Tests for input validators, file loaders, Snowflake adapter, and clean-room hygiene."""

from __future__ import annotations

import csv
import re
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import openpyxl
import pytest

from container_tracker.config import AppSettings
from container_tracker.inputs.base import (
    compute_imo_check_digit,
    compute_iso6346_check_digit,
    map_columns,
    normalize_imo,
    normalize_locode,
    validate_imo,
    validate_iso6346,
)
from container_tracker.inputs.local_files import FileInputAdapter, load_std_lt_file
from container_tracker.inputs.snowflake_loader import (
    SnowflakeInputAdapter,
    read_cached_parquet_row_count,
)
from container_tracker.inputs.synthetic import SyntheticInputAdapter
from container_tracker.models.dcsa import TrackingFidelity
from container_tracker.models.domain import MilestoneScope, RouteRegime

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestIdentifiersAndLocodes:
    def test_iso6346_valid_and_invalid(self) -> None:
        assert compute_iso6346_check_digit("CSQU305438") == 3
        assert validate_iso6346("CSQU3054383") is True
        assert validate_iso6346("csqu-305438-3") is True
        assert validate_iso6346("CSQU3054384") is False
        assert validate_iso6346("MSKU12345") is False
        assert validate_iso6346(None) is False
        assert validate_iso6346("") is False

        with pytest.raises(ValueError):
            compute_iso6346_check_digit("BAD123")

    def test_synthetic_fleet_ids_all_valid(self) -> None:
        ds = SyntheticInputAdapter(seed=42).load()
        assert len(ds.containers) == 42
        assert len(ds.vessels) == 14
        assert len(ds.historical) == 120
        for c in ds.containers:
            assert validate_iso6346(c.container_id), f"Invalid ISO 6346: {c.container_id}"
            assert validate_imo(c.vessel_imo), f"Invalid IMO: {c.vessel_imo}"
        for v in ds.vessels:
            assert validate_imo(v.imo), f"Invalid vessel IMO: {v.imo}"

    def test_imo_validator_and_normalizer(self) -> None:
        # 9*7 + 0*6 + 7*5 + 4*4 + 7*3 + 2*2 = 63+0+35+16+21+4 = 139 -> check digit 9
        assert compute_imo_check_digit("907472") == 9
        assert validate_imo("9074729") is True
        assert validate_imo("IMO 9074729") is True
        assert validate_imo("9074720") is False
        assert validate_imo("12345") is False
        assert validate_imo(None) is False
        assert normalize_imo("IMO 9074729") == "9074729"
        assert normalize_imo("   ") is None

    def test_locode_normalizer_and_column_mapper(self) -> None:
        assert normalize_locode("Shanghai") == "CNSHA"
        assert normalize_locode("rotterdam") == "NLRTM"
        assert normalize_locode("NY/NJ") == "USNYC"
        assert normalize_locode("Tanger Med") == "MAPTM"
        assert normalize_locode("Port-Klang") == "MYPKG"
        assert normalize_locode("  nlrtm ") == "NLRTM"
        assert normalize_locode(None) == ""

        mapped = map_columns(["BL No", "Container Number", "POL", "POD", "DC ETA", "IMO"])
        assert mapped["BL No"] == "shipment_ref"
        assert mapped["Container Number"] == "container_id"
        assert mapped["DC ETA"] == "system_eta_utc"
        assert mapped["IMO"] == "vessel_imo"


class TestLocalFileLoaders:
    def test_csv_loader_dc_scope_guard_and_warnings(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "fleet.csv"
        rows = [
            {
                "BL No": "SHP-100",
                "Container Number": "CSQU3054383",
                "Carrier": "MAEU",
                "IMO": "IMO9074729",
                "POL": "Shanghai",
                "POD": "Rotterdam",
                "Route Regime": "CAPE",
                "DC ETA": "2026-07-10T00:00:00Z",
                "Equipment Type": "40RF",
                "Free Day Calendar": "WORKING",
            },
            {
                "BL No": "SHP-101",
                "Container Number": "",
                "Carrier": "MSCU",
                "IMO": "9074720",  # bad IMO check digit
                "POL": "CNNGB",
                "POD": "DEHAM",
                "Route Regime": "SUEZ",
                "DC ETA": "2026-07-12",
                "Equipment Type": "40HC",
                "Free Day Calendar": "CALENDAR",
            },
            {
                "BL No": "SHP-102",
                "Container Number": "INVALID9999",
                "Carrier": "ONEY",
                "IMO": "9074729",
                "POL": "CNYTN",
                "POD": "USLAX",
                "Route Regime": "DIRECT",
                "DC ETA": "",  # skipped
                "Equipment Type": "40HC",
                "Free Day Calendar": "CALENDAR",
            },
        ]
        with csv_file.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

        ds = FileInputAdapter(csv_file).load()
        assert len(ds.containers) == 2
        assert any("POD vs DC Scope Guard" in w for w in ds.warnings)
        assert ds.containers[0].system_eta_milestone == MilestoneScope.DC_DELIVERY
        assert ds.containers[0].pol_locode == "CNSHA"
        assert ds.containers[0].pod_locode == "NLRTM"
        assert ds.containers[0].tracking_fidelity == TrackingFidelity.CONTAINER_LIVE
        assert ds.containers[0].free_day_calendar == "WORKING"

        # Vessel-only row (null container_id) gets VESSEL_PROXY + bad IMO warning
        assert ds.containers[1].container_id is None
        assert ds.containers[1].tracking_fidelity == TrackingFidelity.VESSEL_PROXY
        assert any("failed IMO check digit" in w for w in ds.warnings)
        assert any("missing or unparseable system_eta_utc" in w for w in ds.warnings)

    def test_xlsx_loader_and_std_lt_file(self, tmp_path: Path) -> None:
        xlsx_path = tmp_path / "fleet.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["shipment_ref", "container_id", "pol", "pod", "pod_eta", "carrier_scac"])
        ws.append(["XLS-01", "CSQU3054383", "Busan", "Los Angeles", "2026-08-01", "ONEY"])
        wb.save(xlsx_path)

        std_csv = tmp_path / "std_lt.csv"
        std_csv.write_text(
            "pol_locode,pod_locode,carrier_scac,route_regime,std_lt_op_days,std_lt_buf_days\n"
            "KRPUS,USLAX,ONEY,DIRECT,15.5,3.0\n",
            encoding="utf-8",
        )

        ds = FileInputAdapter(xlsx_path, std_lt_path=std_csv).load()
        assert len(ds.containers) == 1
        c = ds.containers[0]
        assert c.pol_locode == "KRPUS"
        assert c.pod_locode == "USLAX"
        assert c.system_eta_milestone == MilestoneScope.VESSEL_POD_BERTH
        assert len(ds.std_lts) == 1
        assert ds.std_lts[0].std_lt_op_days == 15.5
        assert ds.std_lts[0].route_regime == RouteRegime.DIRECT
        assert len(load_std_lt_file(std_csv)) == 1


class TestSnowflakeLoaderMocked:
    def test_unconfigured_raises_value_error(self) -> None:
        settings = AppSettings(snowflake_account=None, snowflake_user=None)
        adapter = SnowflakeInputAdapter(settings=settings)
        with pytest.raises(ValueError, match="SNOWFLAKE_ACCOUNT"):
            adapter._connect_params()

    def test_externalbrowser_and_keypair_params(self, tmp_path: Path) -> None:
        sso_settings = AppSettings(
            snowflake_account="acct-demo",
            snowflake_user="analyst@example.com",
            snowflake_warehouse="WH_SC",
            snowflake_role="ROLE_SC",
            snowflake_authenticator="externalbrowser",
        )
        params = SnowflakeInputAdapter(settings=sso_settings)._connect_params()
        assert params["authenticator"] == "externalbrowser"
        assert params["client_store_temporary_credential"] is True
        assert params["account"] == "acct-demo"
        assert "private_key" not in params

        key_file = tmp_path / "rsa_key.p8"
        key_file.write_text("DUMMY PEM", encoding="utf-8")
        kp_settings = AppSettings(
            snowflake_account="acct-demo",
            snowflake_user="svc_ct",
            snowflake_private_key_path=key_file,
            snowflake_private_key_passphrase="secret",
        )
        with patch(
            "container_tracker.inputs.snowflake_loader._load_private_key_der",
            return_value=b"DER-BYTES",
        ) as mock_der:
            kp_params = SnowflakeInputAdapter(settings=kp_settings)._connect_params()
            mock_der.assert_called_once_with(key_file, "secret")
            assert kp_params["private_key"] == b"DER-BYTES"
            assert "authenticator" not in kp_params

    def test_mocked_connector_and_parquet_cache_roundtrip(self, tmp_path: Path) -> None:
        cache_path = tmp_path / "sf_cache.parquet"
        settings = AppSettings(
            snowflake_account="acct-demo",
            snowflake_user="analyst@example.com",
            snowflake_input_view="ANALYTICS.SC.V_INPUT",
            snowflake_std_lt_table="ANALYTICS.SC.T_STD_LT",
        )
        sample_fleet = [
            {
                "SHIPMENT_REF": "SF-001",
                "CONTAINER_ID": "CSQU3054383",
                "CARRIER_SCAC": "MAEU",
                "VESSEL_IMO": "9074729",
                "POL_LOCODE": "CNSHA",
                "POD_LOCODE": "NLRTM",
                "ROUTE_REGIME": "CAPE",
                "SYSTEM_ETA_UTC": "2026-07-20T00:00:00Z",
                "SYSTEM_ETA_MILESTONE": "VESSEL_POD_BERTH",
            }
        ]
        sample_std = [
            {
                "POL_LOCODE": "CNSHA",
                "POD_LOCODE": "NLRTM",
                "CARRIER_SCAC": "MAEU",
                "ROUTE_REGIME": "CAPE",
                "STD_LT_OP_DAYS": 42.0,
                "STD_LT_BUF_DAYS": 4.0,
            }
        ]

        fake_cur = MagicMock()
        fake_cur.fetchall.side_effect = [sample_fleet, sample_std]
        fake_conn = MagicMock()
        fake_conn.cursor.return_value = fake_cur

        fake_sf_conn_mod = types.SimpleNamespace(
            connect=MagicMock(return_value=fake_conn),
            DictCursor=object(),
        )
        fake_sf_pkg = types.ModuleType("snowflake")
        fake_sf_pkg.connector = fake_sf_conn_mod  # type: ignore[attr-defined]

        with (
            patch("container_tracker.inputs.snowflake_loader._try_snowpark_session", return_value=None),
            patch.dict(sys.modules, {"snowflake": fake_sf_pkg, "snowflake.connector": fake_sf_conn_mod}),
        ):
            ds = SnowflakeInputAdapter(settings=settings, cache_parquet=cache_path).load()

        assert len(ds.containers) == 1
        assert ds.containers[0].shipment_ref == "SF-001"
        assert len(ds.std_lts) == 1
        assert ds.std_lts[0].std_lt_op_days == 42.0
        assert cache_path.exists()
        assert read_cached_parquet_row_count(cache_path) == 1

        # Now load offline from Parquet cache only
        cached_ds = SnowflakeInputAdapter(
            settings=settings, cache_parquet=cache_path, use_cache_only=True
        ).load()
        assert cached_ds.source_name.startswith("snowflake-cache:")
        assert len(cached_ds.containers) == 1
        assert cached_ds.containers[0].shipment_ref == "SF-001"

    def test_missing_snowflake_connector_gives_install_hint(self) -> None:
        settings = AppSettings(snowflake_account="acct", snowflake_user="user")
        with (
            patch("container_tracker.inputs.snowflake_loader._try_snowpark_session", return_value=None),
            patch.dict(sys.modules, {"snowflake": None, "snowflake.connector": None}),
            pytest.raises(RuntimeError, match=r"pip install -e \"\.\[snowflake\]\""),
        ):
            SnowflakeInputAdapter(settings=settings).load()


class TestCleanRoomHygiene:
    def test_no_banned_vendors_or_insecure_tls(self) -> None:
        banned_tokens = [
            r"aisstream\.io",
            r"searates",
            r"192\.168\.",
            r"proxmox",
            r"home\s*assistant",
            r"n8n",
        ]
        scan_roots = [PROJECT_ROOT / "src", PROJECT_ROOT / "snowflake", PROJECT_ROOT / "assets"]
        for root in scan_roots:
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix not in {".py", ".js", ".css", ".sql", ".json"}:
                    continue
                text = path.read_text(encoding="utf-8")
                for pattern in banned_tokens:
                    assert not re.search(pattern, text, re.IGNORECASE), (
                        f"Clean-room violation ({pattern}) in {path.relative_to(PROJECT_ROOT)}"
                    )
                if path.suffix == ".py":
                    # Ensure verify=False never appears in executable Python code
                    for lineno, line in enumerate(text.splitlines(), start=1):
                        stripped = line.strip()
                        if stripped.startswith("#") or "forbidden" in stripped.lower() or "never disable" in stripped.lower():
                            continue
                        assert not re.search(r"verify\s*=\s*False", line), (
                            f"Insecure TLS verify=False at {path.relative_to(PROJECT_ROOT)}:{lineno}"
                        )
