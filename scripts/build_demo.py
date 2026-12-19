"""Build the zero-install, zero-CDN GitHub Pages live demo at docs/index.html."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from container_tracker.pipeline import run_control_tower
from container_tracker.render.portable_builder import write_portable_html

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "index.html"
BANNED_CDNS = ("unpkg.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "fonts.googleapis.com")
EXTERNAL_TAG_RE = re.compile(r"<(?:script|link|img)[^>]+(?:src|href)\s*=\s*['\"]https?://", re.IGNORECASE)


def build_demo(output_path: Path = DEFAULT_OUTPUT) -> Path:
    """Generate docs/index.html with the global 42-container synthetic demo preloaded."""
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    dest = write_portable_html(output_path, payload=payload)
    html = dest.read_text(encoding="utf-8")

    if EXTERNAL_TAG_RE.search(html):
        raise RuntimeError(f"External HTTP resource tag detected in {dest}")
    lowered = html.lower()
    for cdn in BANNED_CDNS:
        if cdn in lowered:
            raise RuntimeError(f"Forbidden CDN reference '{cdn}' found in {dest}")
    if 'id="ct-portable-launcher" class="open"' in html:
        raise RuntimeError("Launcher overlay must not block the live 3D Globe on initial load")

    carriers = sorted({c.input.carrier_scac for c in payload.containers})
    lanes = len({(c.input.pol_locode, c.input.pod_locode) for c in payload.containers})
    label = dest.relative_to(REPO_ROOT) if dest.is_relative_to(REPO_ROOT) else dest
    print(
        f"Built {label} ({dest.stat().st_size:,} bytes) — "
        f"{len(payload.containers)} CTN, {len(payload.vessels)} vessels, "
        f"{lanes} corridors, carriers={','.join(carriers)}"
    )
    return dest


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    build_demo(target)
