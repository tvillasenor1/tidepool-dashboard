"""
Trip Mode: a phone-friendly view of the latest nudibranch sightings near the
tidepool you're headed to.

Everything on this page comes from one cached taxon lookup plus one or two
iNaturalist calls, so it should load in a few seconds.
"""

from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import inat_api
from map_view import render_observation_map
from species_config import TIDEPOOL_SITES

LOCAL_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_TAXON = "Nudibranchia"
WINDOW_CHOICES = [7, 30, 90]
MAX_ROWS_SHOWN = 25


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def _relative_day(days_ago: int) -> str:
    if days_ago <= 0:
        return "today"
    if days_ago == 1:
        return "yesterday"
    return f"{days_ago} days ago"


def _format_when(when: pd.Timestamp, has_time: bool) -> str:
    """'Thu Dec 10, 9:42 AM' or 'Thu Dec 10 (time not recorded)'. Avoids %-d so
    it also works on Windows."""
    day = f"{when:%a %b} {when.day}"
    if has_time:
        clock = f"{when:%I:%M %p}".lstrip("0")
        return f"{day}, {clock}"
    return f"{day} (time not recorded)"


def observations_to_frame(results: list, today) -> pd.DataFrame:
    """Flatten iNaturalist observation records into the columns this page needs.
    Records with no usable date are skipped."""
    rows = []
    for r in results:
        taxon = r.get("taxon") or {}
        stamp = r.get("time_observed_at")
        observed_on = r.get("observed_on")
        if stamp:
            when = pd.to_datetime(stamp, utc=True).tz_convert(LOCAL_TZ)
            has_time = True
        elif observed_on:
            when = pd.Timestamp(observed_on).tz_localize(LOCAL_TZ)
            has_time = False
        else:
            continue

        photos = r.get("photos") or []
        photo_url = (photos[0].get("url") or "").replace("square", "small") if photos else None
        sci = taxon.get("name") or "Unidentified"
        common = taxon.get("preferred_common_name")
        obs_id = r.get("id")

        rows.append({
            "when": when,
            "has_time": has_time,
            "days_ago": (today - when.date()).days,
            "scientific": sci,
            "label": common.title() if common else sci,
            "rank": taxon.get("rank"),
            "photo": photo_url or None,
            "link": r.get("uri") or (f"https://www.inaturalist.org/observations/{obs_id}" if obs_id else None),
            "observer": (r.get("user") or {}).get("login"),
            "obscured": bool(r.get("obscured")),
        })
    columns = ["when", "has_time", "days_ago", "scientific", "label", "rank",
               "photo", "link", "observer", "obscured"]
    return pd.DataFrame(rows, columns=columns).sort_values("when", ascending=False, ignore_index=True)


def _species_table(df: pd.DataFrame) -> pd.DataFrame:
    grouped = (
        df.sort_values("when", ascending=False)
        .groupby("scientific", sort=False)
        .agg(
            label=("label", "first"),
            observations=("when", "size"),
            last_when=("when", "max"),
            last_has_time=("has_time", "first"),
            last_days_ago=("days_ago", "min"),
        )
        .reset_index()
        .sort_values("last_when", ascending=False, ignore_index=True)
    )
    grouped["Last seen"] = [
        f"{_format_when(w, t)} · {_relative_day(d)}"
        for w, t, d in zip(grouped["last_when"], grouped["last_has_time"], grouped["last_days_ago"])
    ]
    return grouped.rename(columns={
        "label": "Species", "scientific": "Scientific name", "observations": "Observations",
    })[["Species", "Scientific name", "Observations", "Last seen"]]


# ---------------------------------------------------------------------
# Controls (kept on the page, not the sidebar, so they're easy to reach on a phone)
# ---------------------------------------------------------------------
st.title("🐚 Trip mode")
st.caption("Recent nudibranch sightings on iNaturalist near the tidepool you're headed to.")

site_names = list(TIDEPOOL_SITES.keys())
qp = st.query_params

qp_site = qp.get("site")
site_index = site_names.index(qp_site) if qp_site in site_names else 0
site_name = st.selectbox("Tidepool", site_names, index=site_index)

try:
    qp_window = int(qp.get("window", ""))
except ValueError:
    qp_window = WINDOW_CHOICES[1]
window_days = st.radio(
    "Look back",
    WINDOW_CHOICES,
    index=WINDOW_CHOICES.index(qp_window) if qp_window in WINDOW_CHOICES else 1,
    format_func=lambda d: f"{d} days",
    horizontal=True,
)

# Remember the choice in the URL so a phone bookmark opens straight to it
st.query_params["site"] = site_name
st.query_params["window"] = str(window_days)

site = TIDEPOOL_SITES[site_name]
default_radius = min(max(float(site["radius_km"]), 0.1), 5.0)

with st.expander("Adjust search"):
    radius_km = st.slider("Search radius (km)", 0.1, 5.0, default_radius, 0.1)
    taxon_name = st.text_input(
        "Taxon (scientific name)", value=DEFAULT_TAXON,
        help="Nudibranchia covers all nudibranchs. Try another group, like Asteroidea (sea stars).",
    )
    quality_choice = st.radio(
        "Data quality", ["Research + Needs ID", "Research grade only"], horizontal=True,
        help="Needs-ID sightings are newer and not yet confirmed by the community.",
    )
quality_grade = "research" if quality_choice.startswith("Research grade") else "research,needs_id"

# ---------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------
taxon_label = taxon_name.strip() or DEFAULT_TAXON
today = datetime.now(LOCAL_TZ).date()
d1 = (today - timedelta(days=window_days)).isoformat()

try:
    taxon_id = inat_api.resolve_taxon_ids((taxon_label,)).get(taxon_label)
    if taxon_id is None:
        st.error(f"iNaturalist doesn't recognize “{taxon_label}”. Check the spelling and try again.")
        st.stop()

    with st.spinner("Checking iNaturalist…"):
        data = inat_api.get_recent_observations(
            taxon_ids=(taxon_id,), lat=site["lat"], lng=site["lng"],
            radius_km=radius_km, d1=d1, quality_grade=quality_grade,
        )
        fallback = None
        if not data["results"]:
            # Nothing in the window: find the latest sightings ever so the page
            # still answers "what was seen here most recently?"
            fallback = inat_api.get_recent_observations(
                taxon_ids=(taxon_id,), lat=site["lat"], lng=site["lng"],
                radius_km=radius_km, d1=None, quality_grade=quality_grade,
                per_page=10, max_pages=1,
            )
except inat_api.INatAPIError as e:
    st.error(f"Couldn't load sightings from iNaturalist: {e}")
    st.info("This is usually a brief rate limit or network hiccup. Reload in a minute.")
    st.stop()

# Link out to iNaturalist's own map for this same search
explore_url = "https://www.inaturalist.org/observations?" + urlencode({
    "lat": site["lat"], "lng": site["lng"], "radius": radius_km,
    "taxon_id": taxon_id, "d1": d1, "order_by": "observed_on", "subview": "map",
})

# ---------------------------------------------------------------------
# Empty window: show the most recent sightings that exist
# ---------------------------------------------------------------------
if not data["results"]:
    st.warning(f"No sightings of {taxon_label} within {radius_km:g} km of {site_name} in the last {window_days} days.")
    older = observations_to_frame(fallback["results"], today) if fallback else pd.DataFrame()
    if older.empty:
        st.info("No sightings have been logged here at all with these settings. Try a larger radius or the Explore page.")
    else:
        newest = older.iloc[0]
        st.subheader("Most recent sightings here")
        st.write(
            f"The newest was **{newest['label']}**, "
            f"{_format_when(newest['when'], newest['has_time'])} ({_relative_day(newest['days_ago'])})."
        )
        st.dataframe(
            _species_table(older), hide_index=True, width="stretch",
        )
    st.link_button("Open this area on iNaturalist", explore_url)
    st.stop()

# ---------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------
df = observations_to_frame(data["results"], today)
if df.empty:
    st.info("iNaturalist returned sightings but none had a usable date.")
    st.stop()

species_df = df[df["rank"].isin(["species", "subspecies", "variety", "form", "hybrid"])]
newest = df.iloc[0]

c1, c2, c3 = st.columns(3)
c1.metric("Sightings", f"{len(df):,}")
c2.metric("Species", f"{species_df['scientific'].nunique():,}")
c3.metric("Latest", _relative_day(int(newest["days_ago"])))

total = data.get("total_results", len(df))
if total > len(df):
    st.caption(
        f"Showing the latest {len(df):,} of {total:,} matching sightings. "
        "The species table covers only these; shorten the look-back to see everything."
    )

st.subheader("What's been seen")
st.dataframe(
    _species_table(df),
    hide_index=True,
    width="stretch",
    column_config={
        "Observations": st.column_config.NumberColumn(width="small"),
    },
)

st.subheader("Latest sightings")
recent = df.head(MAX_ROWS_SHOWN).copy()
recent["When"] = [_format_when(w, t) for w, t in zip(recent["when"], recent["has_time"])]
view = recent[["photo", "label", "When", "observer", "link"]].rename(columns={
    "photo": "Photo", "label": "Species", "observer": "Observer", "link": "Link",
})
st.dataframe(
    view,
    hide_index=True,
    width="stretch",
    column_config={
        "Photo": st.column_config.ImageColumn("Photo", width="small"),
        "Link": st.column_config.LinkColumn("Link", display_text="Open"),
    },
)
if len(df) > MAX_ROWS_SHOWN:
    st.caption(f"Showing the newest {MAX_ROWS_SHOWN} of {len(df):,} sightings.")

st.subheader("Where they were seen")
render_observation_map(
    data["results"], key="trip_map", total_results=total,
    search_circle=(site["lat"], site["lng"], radius_km, site_name), height=480,
)

st.link_button("Open this area on iNaturalist", explore_url)

with st.expander("How to read this"):
    st.markdown(
        "- **Sightings** are iNaturalist observations, not individual animals. "
        "One observation can show several slugs, and iNaturalist has no standard individual count.\n"
        "- **Time not recorded** means the observer logged a date without a time of day.\n"
        "- Sightings are posted after the fact, sometimes days later, so “latest” means "
        "latest logged, not what's out there right now.\n"
        "- Times are shown in Pacific time.\n"
        "- Data comes straight from iNaturalist and is cached for about 5 minutes."
    )
