"""
One-off helper: resolve every scientific name in species_config.py (plus
Nudibranchia, used by Trip Mode) to an iNaturalist taxon ID and save them to
taxa.json. The app reads taxa.json at startup, so cold starts skip ~20 slow,
rate-limited API lookups.

Usage (from the project folder, with the venv active):
    python build_taxa.py

Then commit taxa.json. Re-run it if you add species to species_config.py.
Review the printout: any line where the matched name differs from the one you
asked for deserves a look before you commit.
"""

import json
import time
from pathlib import Path

import requests

from species_config import TIDEPOOL_SPECIES

BASE_URL = "https://api.inaturalist.org/v1"
USER_AGENT = "sd-tidepool-dashboard/1.1 (contact: your-email@example.com)"
OUT = Path(__file__).with_name("taxa.json")
EXTRA_NAMES = ["Nudibranchia"]


def lookup(name: str):
    resp = requests.get(
        f"{BASE_URL}/taxa",
        params={"q": name, "is_active": "true", "per_page": 5},
        headers={"User-Agent": USER_AGENT},
        timeout=20,
    )
    resp.raise_for_status()
    results = resp.json().get("results", [])
    if not results:
        return None, None
    match = next((r for r in results if r.get("name", "").lower() == name.lower()), None)
    chosen = match or results[0]
    return chosen["id"], chosen.get("name")


def main():
    names = list(dict.fromkeys(
        EXTRA_NAMES + [item["name"] for items in TIDEPOOL_SPECIES.values() for item in items]
    ))
    existing = json.loads(OUT.read_text()) if OUT.exists() else {}
    taxa = {}
    for name in names:
        taxon_id, matched = lookup(name)
        flag = "" if matched and matched.lower() == name.lower() else "   <-- CHECK: not an exact match"
        print(f"{name:40s} -> {taxon_id}  ({matched}){flag}")
        if taxon_id is not None:
            taxa[name] = taxon_id
        time.sleep(1.1)  # stay under iNaturalist's ~1 request/second guidance
    existing.update(taxa)
    OUT.write_text(json.dumps(existing, indent=2, sort_keys=True) + "\n")
    print(f"\nWrote {len(existing)} taxa to {OUT.name}")


if __name__ == "__main__":
    main()
