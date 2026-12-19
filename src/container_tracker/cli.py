"""Pure-Python Windows/Mac/Linux CLI for Container Control Tower."""

from __future__ import annotations

import contextlib
import importlib.util
import os
import platform
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import click

from container_tracker.adapters.base import build_corporate_http_client
from container_tracker.adapters.digitraffic_ais import DIGITRAFFIC_AIS_LOCATIONS_URL
from container_tracker.adapters.imf_portwatch import CHOKEPOINTS_URL
from container_tracker.adapters.maersk import MaerskApiAdapter
from container_tracker.adapters.noaa_weather import NOAA_NHC_CURRENT_STORMS_URL
from container_tracker.config import configure_corporate_tls, get_settings
from container_tracker.engine import (
    build_exec_brief_html,
    build_exec_brief_markdown,
    export_calibrated_std_lt_csv,
)
from container_tracker.models.analytics import ControlTowerPayload, WhatIfShock
from container_tracker.models.domain import MilestoneScope
from container_tracker.pipeline import VALID_SCENARIOS, export_payload_csvs, run_control_tower
from container_tracker.render import build_control_tower_html, write_portable_html

_MILESTONE_MAP = {
    "pod": MilestoneScope.VESSEL_POD_BERTH,
    "dc": MilestoneScope.DC_DELIVERY,
}

_SOURCE_CHOICES = click.Choice(["synthetic", "csv", "excel", "parquet", "snowflake"], case_sensitive=False)


def _print_summary(payload: ControlTowerPayload, html_path: Path | None = None) -> None:
    k = payload.kpis
    click.echo("")
    click.secho("══ MARITIME CONTROL TOWER SUMMARY ══", fg="cyan", bold=True)
    click.echo(
        f"Source: {payload.source_mode}  |  Scenario: {payload.scenario_name}  |  "
        f"As-Of: {payload.generated_at_utc.strftime('%Y-%m-%d %H:%MZ')}"
    )
    sh = payload.active_shock
    if any((sh.speed_delta_kn, sh.pod_congestion_extra_days, sh.free_time_delta_days, sh.chokepoint_extra_days)):
        click.echo(
            f"Active Shock: speed={sh.speed_delta_kn:+.1f} kn  pod=+{sh.pod_congestion_extra_days:.1f}d  "
            f"free_time={sh.free_time_delta_days:+d}d  chokepoint=+{sh.chokepoint_extra_days:.1f}d"
        )
    click.echo(
        f"Fleet: {k.total_containers} containers across {k.total_vessels} vessels  |  "
        f"Avg Diff vs ERP: {k.avg_diff_vs_sys_days:+.2f}d  |  D&D Exposure: ${k.total_dnd_exposure_usd:,.0f}"
    )
    click.echo(
        f"Pace:  FASTER={k.faster_count}  ON_PACE={k.on_pace_count}  "
        f"SLOWER={k.slower_count}  LAGGING={k.lagging_count}  SILENT_SLIP={k.silent_slip_count}"
    )

    crunches = [w for w in payload.arrival_waves if w.is_crunch]
    if crunches:
        top_c = crunches[0]
        click.echo(
            f"Arrival Waves: {len(crunches)} crunch window(s) — top {top_c.pod_locode} on {top_c.date} "
            f"({top_c.container_count} CTN / {top_c.vessel_count} ships, +${top_c.estimated_extra_dd_usd:,.0f} surge)"
        )

    click.echo("\nTop Priority Risks:")
    click.echo(f"{'REF':<12} {'CONTAINER':<13} {'LANE':<13} {'PACE':<12} {'DIFF':>7} {'RISK':>6} {'D&D($)':>8}")
    click.echo("-" * 77)
    for tc in payload.containers[:8]:
        cid = tc.input.container_id or "(vessel-only)"
        lane = f"{tc.input.pol_locode}->{tc.input.pod_locode}"
        click.echo(
            f"{tc.input.shipment_ref:<12} {cid:<13} {lane:<13} "
            f"{tc.eta.pace_status.value:<12} {tc.eta.diff_exp_vs_sys_days:>+6.1f}d "
            f"{tc.risk.total_score:>5.1f} {tc.risk.dnd.total_exposure_usd:>8,.0f}"
        )

    click.echo("\nChokepoint Status:")
    for cp in sorted(payload.chokepoints, key=lambda c: -c.disruption_score)[:5]:
        click.echo(
            f"  - {cp.name:<18} [{cp.status:<8}] score={cp.disruption_score:>4.0f}  "
            f"vol={cp.transit_change_pct:>+5.0f}%  delay=+{cp.avg_delay_days:.1f}d ({cp.source})"
        )
    if html_path is not None:
        click.secho(f"\nDashboard written -> {html_path.resolve()}", fg="green")


def _configure_utf8_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 with replace fallback for Windows cp1252 pipes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(OSError, ValueError, AttributeError):
                stream.reconfigure(encoding="utf-8", errors="replace")


@click.group()
def main() -> None:
    """Container Control Tower — WorldMonitor Fleet Pace & 5-Clock ETA CLI."""
    _configure_utf8_stdio()


@main.command()
@click.option("--scenario", type=click.Choice(VALID_SCENARIOS, case_sensitive=False), default="baseline", show_default=True, help="What-if maritime disruption scenario.")
@click.option("--output", type=click.Path(path_type=Path), default=Path("output/control_tower_demo.html"), show_default=True, help="Output path for standalone zero-CDN HTML dashboard.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open HTML in default browser.")
def demo(scenario: str, output: Path, open_browser: bool) -> None:
    """Run seeded synthetic fleet 100% offline and generate standalone HTML Control Tower."""
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario=scenario)
    html_doc = build_control_tower_html(payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html_doc, encoding="utf-8")
    _print_summary(payload, output)
    if open_browser:
        webbrowser.open(output.resolve().as_uri())


@main.command()
@click.option("--source", type=_SOURCE_CHOICES, default="synthetic", show_default=True)
@click.option("--input", "input_path", type=click.Path(path_type=Path), default=None, help="Input fleet file.")
@click.option("--std-lt", "std_lt_path", type=click.Path(path_type=Path), default=None, help="Lane Std-LT file.")
@click.option("--milestone", type=click.Choice(["pod", "dc"], case_sensitive=False), default=None, help="Target milestone scope (pod=VESSEL_POD_BERTH, dc=DC_DELIVERY).")
@click.option("--live/--offline", default=False, show_default=True, help="Query commercial-safe live HTTPS feeds.")
@click.option("--scenario", type=click.Choice(VALID_SCENARIOS, case_sensitive=False), default="baseline", show_default=True)
@click.option("--speed-delta", type=float, default=0.0, show_default=True, help="Custom fleet speed shock (kn).")
@click.option("--pod-delay", type=float, default=0.0, show_default=True, help="Extra POD anchorage wait shock (days).")
@click.option("--free-time-delta", type=int, default=0, show_default=True, help="Free-time delta shock (days).")
@click.option("--chokepoint-delay", type=float, default=0.0, show_default=True, help="Extra chokepoint delay (days).")
@click.option("--cache-parquet", type=click.Path(path_type=Path), default=None, help="Snowflake Parquet cache path.")
@click.option("--output", type=click.Path(path_type=Path), default=Path("output/control_tower.html"), show_default=True)
@click.option("--export-csv", type=click.Path(path_type=Path), default=None, help="Directory for CSV exports.")
@click.option("--persist/--no-persist", default=False, help="Save daily ETA snapshots to local DuckDB.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open generated HTML in browser.")
def run(
    source: str, input_path: Path | None, std_lt_path: Path | None, milestone: str | None,
    live: bool, scenario: str, speed_delta: float, pod_delay: float, free_time_delta: int,
    chokepoint_delay: float, cache_parquet: Path | None, output: Path, export_csv: Path | None,
    persist: bool, open_browser: bool,
) -> None:
    """Run full Control Tower reconciliation on synthetic, CSV/Excel/Parquet, or Snowflake data."""
    target_ms = _MILESTONE_MAP[milestone.lower()] if milestone else None
    shock = WhatIfShock(
        speed_delta_kn=speed_delta,
        pod_congestion_extra_days=pod_delay,
        free_time_delta_days=free_time_delta,
        chokepoint_extra_days=chokepoint_delay,
    )
    try:
        payload = run_control_tower(
            source=source,
            input_path=input_path,
            std_lt_path=std_lt_path,
            live_feeds=live,
            scenario=scenario,
            shock=shock,
            target_milestone=target_ms,
            cache_parquet=cache_parquet,
            persist_snapshots=persist,
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    html_doc = build_control_tower_html(payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html_doc, encoding="utf-8")
    _print_summary(payload, output)

    if export_csv is not None:
        paths = export_payload_csvs(payload, export_csv)
        for p in paths:
            click.echo(f"CSV exported -> {p.resolve()}")
    if open_browser:
        webbrowser.open(output.resolve().as_uri())


@main.command()
@click.option("--output", type=click.Path(path_type=Path), default=Path("dist/container_control_tower_portable.html"), show_default=True, help="Output path for zero-install single-file portable HTML.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open portable HTML in default browser.")
def portable(output: Path, open_browser: bool) -> None:
    """Build zero-install single-file portable HTML with demo + Column-Mapping Wizard."""
    dest = write_portable_html(output)
    click.secho(f"Portable HTML written -> {dest.resolve()} ({dest.stat().st_size:,} bytes)", fg="green")
    if open_browser:
        webbrowser.open(dest.resolve().as_uri())


@main.command()
@click.option("--since", "since_date", type=str, default=None, help="Baseline date YYYY-MM-DD (defaults to yesterday).")
@click.option("--source", type=_SOURCE_CHOICES, default="synthetic", show_default=True)
@click.option("--input", "input_path", type=click.Path(path_type=Path), default=None, help="Input fleet file.")
@click.option("--std-lt", "std_lt_path", type=click.Path(path_type=Path), default=None, help="Lane Std-LT file.")
@click.option("--scenario", type=click.Choice(VALID_SCENARIOS, case_sensitive=False), default="baseline", show_default=True)
def delta(
    since_date: str | None,
    source: str,
    input_path: Path | None,
    std_lt_path: Path | None,
    scenario: str,
) -> None:
    """Print 'What Changed Since <Date>' (Slipped, Sped Up, Regimes, Silent Slips, D&D)."""
    try:
        payload = run_control_tower(
            source=source, input_path=input_path, std_lt_path=std_lt_path, live_feeds=False, scenario=scenario
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    avail = payload.available_since_dates
    if not avail or not payload.change_logs:
        click.echo("No historical comparison dates available yet. Run with --persist to capture daily snapshots.")
        return

    chosen = since_date.strip() if since_date else (payload.default_since_date or avail[0])
    snap = payload.change_logs.get(chosen)
    if snap is None:
        opts = ", ".join(avail[:10])
        raise click.ClickException(f"No snapshot available for --since={chosen}. Available dates: {opts}")

    click.echo("")
    click.secho(f"══ WHAT CHANGED SINCE {snap.label.upper()} ══", fg="cyan", bold=True)
    click.echo(
        f"Source: {payload.source_mode}  |  Scenario: {payload.scenario_name}  |  "
        f"As-Of: {payload.generated_at_utc.strftime('%Y-%m-%d %H:%MZ')}"
    )
    click.echo(
        f"Slipped: {snap.slipped_count}  |  Sped Up: {snap.sped_up_count}  |  "
        f"Regime Switches: {snap.regime_switched_count}  |  New Silent Slips: {snap.new_silent_slips}  |  "
        f"D&D Entries: {snap.new_dnd_entries}  |  Avg Δ: {snap.avg_diff_delta_days:+.2f}d"
    )
    if not snap.items:
        click.echo(f"\nNo material container deltas detected since {snap.since_date}.")
    else:
        click.echo(
            f"\n{'CONTAINER':<13} {'LANE':<12} {'SCAC':<5} {'TYPE':<16} {'PREV':>6} {'CURR':>6} {'Δ(d)':>6}  {'ETA SHIFT':<23} {'SUMMARY'}"
        )
        click.echo("-" * 116)
        for it in snap.items:
            eta_mv = f"{it.prev_eta}->{it.curr_eta}" if it.prev_eta and it.curr_eta else "—"
            click.echo(
                f"{it.container_id:<13} {it.lane:<12} {it.carrier_scac:<5} {it.change_type:<16} "
                f"{it.prev_diff_days:>+5.1f}d {it.curr_diff_days:>+5.1f}d {it.delta_days:>+5.1f}d  "
                f"{eta_mv:<23} {it.summary}"
            )
    click.echo(f"\nAvailable --since dates ({len(avail)}): {', '.join(avail[:8])}{' ...' if len(avail) > 8 else ''}")


@main.command()
@click.option("--source", type=_SOURCE_CHOICES, default="synthetic", show_default=True)
@click.option("--input", "input_path", type=click.Path(path_type=Path), default=None, help="Input fleet file.")
@click.option("--std-lt", "std_lt_path", type=click.Path(path_type=Path), default=None, help="Lane Std-LT file.")
@click.option("--scenario", type=click.Choice(VALID_SCENARIOS, case_sensitive=False), default="baseline", show_default=True)
@click.option("--out-dir", type=click.Path(path_type=Path), default=Path("output"), show_default=True, help="Output directory for exec_brief.md and exec_brief.html.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open printable HTML brief in browser.")
def brief(
    source: str, input_path: Path | None, std_lt_path: Path | None, scenario: str, out_dir: Path, open_browser: bool
) -> None:
    """Generate 1-page Morning Standup Brief (Markdown + printable HTML) and print preview."""
    try:
        payload = run_control_tower(
            source=source, input_path=input_path, std_lt_path=std_lt_path, live_feeds=False, scenario=scenario
        )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    md_text, html_text = build_exec_brief_markdown(payload), build_exec_brief_html(payload)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path, html_path = out_dir / "exec_brief.md", out_dir / "exec_brief.html"
    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")

    click.secho("\n══ MORNING STANDUP EXECUTIVE BRIEF PREVIEW ══\n", fg="cyan", bold=True)
    click.echo(md_text)
    click.secho(f"\nMarkdown brief -> {md_path.resolve()}", fg="green")
    click.secho(f"Printable HTML -> {html_path.resolve()}", fg="green")
    if open_browser:
        webbrowser.open(html_path.resolve().as_uri())


@main.command()
@click.option("--port", type=int, default=8501, show_default=True, help="Streamlit HTTP port.")
def ui(port: int) -> None:
    """Launch the interactive Streamlit Control Tower app."""
    app_path = Path(__file__).resolve().parent / "streamlit_app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_path), "--server.port", str(port)]
    click.echo(f"Launching Streamlit Control Tower on http://localhost:{port} ...")
    raise SystemExit(subprocess.call(cmd))


@main.command()
@click.option("--source", type=_SOURCE_CHOICES, default="synthetic", show_default=True)
@click.option("--input", "input_path", type=click.Path(path_type=Path), default=None)
@click.option("--std-lt", "std_lt_path", type=click.Path(path_type=Path), default=None)
@click.option("--output", type=click.Path(path_type=Path), default=Path("output/calibrated_std_lt.csv"), show_default=True)
def calibrate(source: str, input_path: Path | None, std_lt_path: Path | None, output: Path) -> None:
    """Audit ERP Standard Lead-Time drift per regime and export calibrated_std_lt.csv."""
    payload = run_control_tower(source=source, input_path=input_path, std_lt_path=std_lt_path, live_feeds=False)
    export_calibrated_std_lt_csv(payload.calibrations, output)

    click.secho("\n══ ERP STANDARD LEAD-TIME CALIBRATION AUDIT ══", fg="cyan", bold=True)
    click.echo(
        f"{'LANE':<12} {'SCAC':<5} {'REGIME':<7} {'N':>3} {'STD_OP':>6} "
        f"{'P50':>6} {'P80':>6} {'BIAS':>6} {'REC_OP':>6} {'STATUS'}"
    )
    click.echo("-" * 82)
    for rec in payload.calibrations:
        lane = f"{rec.pol_locode}->{rec.pod_locode}"
        rec_op = f"{rec.recommended_op_days:>6.1f}" if rec.recommended_op_days is not None else "   n/a"
        click.echo(
            f"{lane:<12} {rec.carrier_scac:<5} {rec.route_regime.value:<7} {rec.sample_size:>3d} "
            f"{rec.current_op_days:>6.1f} {rec.observed_p50_days:>6.1f} {rec.observed_p80_days:>6.1f} "
            f"{rec.std_lt_bias_days:>+6.1f} {rec_op} {rec.status}"
        )
    click.secho(f"\nExported calibration CSV -> {output.resolve()}", fg="green")


@main.command()
@click.option("--check-network/--offline", default=True, show_default=True, help="Test 4s HTTPS reachability to public feeds.")
def doctor(check_network: bool) -> None:
    """Run environment, TLS truststore, Snowflake, and HTTPS diagnostics."""
    settings = get_settings()
    click.secho("══ MARITIME CONTROL TOWER — ENVIRONMENT & TLS DOCTOR ══", fg="cyan", bold=True)

    py_ok = sys.version_info >= (3, 11)
    has_fail = not py_ok
    click.echo(f"[{'OK' if py_ok else 'FAIL'}] Python {platform.python_version()} on {platform.system()} ({platform.machine()})")

    tls_ok, tls_msg = configure_corporate_tls()
    click.echo(f"[{'OK' if tls_ok else 'WARN'}] OS TLS Truststore: {tls_msg}")
    if not tls_ok:
        click.echo("       Fix: pip install truststore (never disable TLS verify=False).")

    proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or settings.https_proxy
    click.echo(f"[INFO] HTTPS_PROXY: {proxy or '(not set — direct HTTPS)'}")

    try:
        import searoute  # type: ignore[import-untyped]

        sample = searoute.searoute([121.82, 31.23], [4.05, 51.95])
        nm = round(float(sample.get("properties", {}).get("length", 0.0)) * 0.539957, 0)
        click.echo(f"[OK]   searoute available (CNSHA->NLRTM sample ~{nm:.0f} nm)")
    except Exception as exc:
        has_fail = True
        click.echo(f"[FAIL] searoute check failed: {exc}")
        click.echo("       Fix: pip install searoute>=1.4")

    sf_installed = importlib.util.find_spec("snowflake") is not None and importlib.util.find_spec("snowflake.connector") is not None
    if sf_installed and settings.snowflake_configured():
        click.echo(f"[OK]   Snowflake ready (account={settings.snowflake_account}, auth={settings.snowflake_authenticator})")
    elif sf_installed:
        click.echo("[INFO] Snowflake connector installed; set SNOWFLAKE_ACCOUNT & SNOWFLAKE_USER in .env to connect.")
    else:
        click.echo('[INFO] Optional Snowflake extra not installed. Fix: pip install -e ".[snowflake]"')

    maersk = MaerskApiAdapter(settings=settings, timeout_seconds=4.0)
    if not maersk.is_configured:
        click.echo("[INFO] Maersk DCSA v2.2 API: unconfigured — see docs/MAERSK_API_SETUP.md ($0 BCO OAuth2 keys).")
    elif not check_network:
        click.echo(f"[OK]   Maersk DCSA v2.2 API: READY ({maersk.env}, {maersk.base_url}; token probe skipped --offline).")
    else:
        mres = maersk.check_connectivity()
        tag = "OK" if mres.get("ok") else "WARN"
        click.echo(f"[{tag:<4}] Maersk DCSA v2.2 API: {'READY — ' if mres.get('ok') else ''}{mres.get('message', '')}")

    if not check_network:
        click.echo("[SKIP] Network checks skipped (--offline).")
        if has_fail:
            raise SystemExit(1)
        return

    click.echo("\nPublic Commercial-Safe HTTPS Checks (4s timeout):")
    probes = [
        ("IMF PortWatch (ArcGIS)", CHOKEPOINTS_URL, {"where": "1=1", "returnCountOnly": "true", "f": "json"}),
        ("NOAA NHC Cyclones", NOAA_NHC_CURRENT_STORMS_URL, None),
        ("Digitraffic Finland AIS", DIGITRAFFIC_AIS_LOCATIONS_URL, None),
    ]
    for label, url, params in probes:
        t0 = time.perf_counter()
        try:
            headers = {"Digitraffic-User": "ContainerControlTower/0.1"} if "digitraffic" in url else None
            with build_corporate_http_client(timeout_seconds=4.0, headers=headers) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
            ms = round((time.perf_counter() - t0) * 1000.0)
            click.echo(f"[OK]   {label:<26} HTTP {resp.status_code} ({ms} ms)")
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000.0)
            click.echo(f"[WARN] {label:<26} unreachable ({type(exc).__name__}, {ms} ms)")
            click.echo("       Fix: check HTTPS_PROXY / firewall allowlist, or run with --offline.")
    if has_fail:
        raise SystemExit(1)
