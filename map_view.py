"""
Shared observation map used by Trip Mode and Explore.

What it does:
- Satellite imagery by default (Esri World Imagery), with a street-map option
  in the layer switcher at the top right of the map.
- One dot per observation at its reported location. Dots stay the same pixel
  size at every zoom level, so you can zoom in as far as the imagery goes.
- Tap or click a dot for a popup: photo, species, date and time, observer,
  GPS accuracy, and a link to the observation on iNaturalist.
- Dots are colored by species (the 8 most common, everything else grey).
- Observations whose location iNaturalist has obscured are hidden by default,
  because their dot is a random point inside a roughly 20 km box and not the
  real spot. A checkbox shows them as hollow orange rings.
- Optional GPS accuracy circles, a "find me" button and a fullscreen button.
"""

import html
from zoneinfo import ZoneInfo

import folium
import pandas as pd
import streamlit as st
from folium.plugins import Fullscreen, LocateControl
from streamlit_folium import st_folium

LOCAL_TZ = ZoneInfo("America/Los_Angeles")

SATELLITE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/"
    "World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
SATELLITE_ATTR = "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"

# Bright colors that read well on satellite imagery
PALETTE = ["#ff3b30", "#34c759", "#ffd60a", "#0a84ff", "#ff9500", "#bf5af2", "#32ade6", "#ff2d92"]
OTHER_COLOR = "#aeb4bb"
OBSCURED_COLOR = "#ff9500"
MAX_ACCURACY_CIRCLE_M = 1000  # ignore very uncertain fixes; they'd swamp the map


def _format_when(when: pd.Timestamp, has_time: bool) -> str:
    day = f"{when:%a %b} {when.day}, {when.year}"
    if has_time:
        return f"{day}, " + f"{when:%I:%M %p}".lstrip("0")
    return f"{day} (time not recorded)"


def records_to_points(records: list) -> pd.DataFrame:
    """Flatten iNaturalist observation records into one row per mappable observation."""
    rows = []
    for r in records:
        coords = (r.get("geojson") or {}).get("coordinates")
        if not coords or len(coords) < 2:
            continue
        taxon = r.get("taxon") or {}
        stamp = r.get("time_observed_at")
        observed_on = r.get("observed_on")
        if stamp:
            when, has_time = pd.to_datetime(stamp, utc=True).tz_convert(LOCAL_TZ), True
        elif observed_on:
            when, has_time = pd.Timestamp(observed_on).tz_localize(LOCAL_TZ), False
        else:
            when, has_time = None, False

        photos = r.get("photos") or []
        photo = (photos[0].get("url") or "").replace("square", "small") if photos else ""
        common = taxon.get("preferred_common_name")
        sci = taxon.get("name") or "Unidentified"
        obs_id = r.get("id")
        rows.append({
            "lat": coords[1], "lon": coords[0],
            "scientific": sci,
            "label": common.title() if common else sci,
            "when": when, "has_time": has_time,
            "observer": (r.get("user") or {}).get("login") or "",
            "quality": r.get("quality_grade") or "",
            "accuracy_m": r.get("positional_accuracy"),
            "obscured": bool(r.get("obscured")),
            "photo": photo,
            "link": r.get("uri") or (f"https://www.inaturalist.org/observations/{obs_id}" if obs_id else ""),
        })
    return pd.DataFrame(rows, columns=[
        "lat", "lon", "scientific", "label", "when", "has_time", "observer",
        "quality", "accuracy_m", "obscured", "photo", "link",
    ])


def _popup_html(p) -> str:
    esc = html.escape
    parts = ['<div style="font-family:sans-serif;font-size:13px;line-height:1.35;width:220px">']
    if p.photo:
        parts.append(
            f'<img src="{esc(p.photo, quote=True)}" loading="lazy" '
            'style="width:100%;border-radius:4px;margin-bottom:6px">'
        )
    parts.append(f"<b>{esc(p.label)}</b>")
    if p.label != p.scientific:
        parts.append(f"<br><i>{esc(p.scientific)}</i>")
    if p.when is not None and not pd.isna(p.when):
        parts.append(f"<br>{esc(_format_when(p.when, p.has_time))}")
    if p.observer:
        parts.append(f"<br>Observer: {esc(p.observer)}")
    if p.quality:
        parts.append(f"<br>Status: {esc(p.quality.replace('_', ' '))}")
    if p.accuracy_m is not None and not pd.isna(p.accuracy_m):
        parts.append(f"<br>GPS accuracy: ±{p.accuracy_m:,.0f} m")
    if p.obscured:
        parts.append(
            '<br><span style="color:#b45f00">Location obscured by iNaturalist; '
            "the dot is not the exact spot.</span>"
        )
    if p.link:
        parts.append(
            f'<br><a href="{esc(p.link, quote=True)}" target="_blank" rel="noopener">'
            "Open on iNaturalist</a>"
        )
    parts.append("</div>")
    return "".join(parts)


def build_map(points: pd.DataFrame, colors: dict, show_accuracy: bool = False,
              search_circle: tuple = None) -> folium.Map:
    """points: output of records_to_points (already filtered).
    colors: {scientific_name: hex}. search_circle: (lat, lng, radius_km, name)."""
    if not points.empty:
        center = [points["lat"].mean(), points["lon"].mean()]
    elif search_circle:
        center = [search_circle[0], search_circle[1]]
    else:
        center = [32.75, -117.25]

    m = folium.Map(location=center, zoom_start=14, tiles=None, control_scale=True,
                   zoom_control=True, prefer_canvas=True)
    folium.TileLayer(
        tiles=SATELLITE_URL, attr=SATELLITE_ATTR, name="Satellite",
        max_zoom=21, max_native_zoom=19,
    ).add_to(m)
    folium.TileLayer("OpenStreetMap", name="Street map", max_zoom=21, max_native_zoom=19).add_to(m)

    if search_circle:
        lat, lng, radius_km, name = search_circle
        folium.Circle(
            [lat, lng], radius=radius_km * 1000, color="#ffffff", weight=2,
            dash_array="6 6", fill=False, tooltip=f"{name}: search area ({radius_km:g} km)",
        ).add_to(m)

    exact = folium.FeatureGroup(name="Observations", show=True)
    for p in points.itertuples(index=False):
        if p.obscured:
            folium.CircleMarker(
                [p.lat, p.lon], radius=8, color=OBSCURED_COLOR, weight=2, dash_array="3 3",
                fill=False, tooltip=f"{p.label} (obscured location)",
                popup=folium.Popup(_popup_html(p), max_width=260),
            ).add_to(exact)
            continue
        if show_accuracy and p.accuracy_m and not pd.isna(p.accuracy_m) and p.accuracy_m <= MAX_ACCURACY_CIRCLE_M:
            folium.Circle(
                [p.lat, p.lon], radius=float(p.accuracy_m), color="#ffffff", weight=1,
                fill=True, fill_opacity=0.12, interactive=False,
            ).add_to(exact)
        folium.CircleMarker(
            [p.lat, p.lon], radius=7, color="#ffffff", weight=1.5,
            fill=True, fill_color=colors.get(p.scientific, OTHER_COLOR), fill_opacity=0.95,
            tooltip=p.label, popup=folium.Popup(_popup_html(p), max_width=260),
        ).add_to(exact)
    exact.add_to(m)

    if not points.empty:
        m.fit_bounds(
            [[points["lat"].min(), points["lon"].min()], [points["lat"].max(), points["lon"].max()]],
            padding=(30, 30), max_zoom=18,
        )

    Fullscreen(position="topleft").add_to(m)
    LocateControl(auto_start=False, position="topleft", strings={"title": "Show my location"}).add_to(m)
    folium.LayerControl(collapsed=True, position="topright").add_to(m)
    return m


def render_observation_map(records: list, key: str, total_results: int = None,
                           search_circle: tuple = None, height: int = 520) -> None:
    """Draw the map plus its options and legend. `key` must be unique per page."""
    points = records_to_points(records)

    with st.expander("Map options"):
        show_obscured = st.checkbox(
            "Show obscured locations", value=False, key=f"{key}_obscured",
            help="iNaturalist blurs the location of sensitive species and of observers who "
                 "choose it. Those dots sit at a random spot in a box about 20 km wide.",
        )
        show_accuracy = st.checkbox(
            "Show GPS accuracy circles", value=False, key=f"{key}_accuracy",
            help="Each circle is the observer's reported GPS uncertainty (up to 1 km).",
        )

    n_obscured = int(points["obscured"].sum()) if not points.empty else 0
    shown = points if show_obscured else points[~points["obscured"]]

    if shown.empty:
        msg = "No observations with a mappable location match these filters."
        if n_obscured and not show_obscured:
            msg += f" {n_obscured} have obscured locations; turn on “Show obscured locations” to see them."
        st.info(msg)
        return

    # Color the 8 most common species; everything else is grey
    counts = shown["scientific"].value_counts()
    top = list(counts.index[:len(PALETTE)])
    colors = {name: PALETTE[i] for i, name in enumerate(top)}

    m = build_map(shown, colors, show_accuracy=show_accuracy, search_circle=search_circle)
    st_folium(m, height=height, use_container_width=True, returned_objects=[], key=key)

    labels = shown.drop_duplicates("scientific").set_index("scientific")["label"]
    legend = [
        f'<span style="color:{colors[name]};font-size:1.1em">●</span> {html.escape(labels[name])} ({counts[name]})'
        for name in top
    ]
    if len(counts) > len(top):
        others = int(counts.iloc[len(top):].sum())
        legend.append(f'<span style="color:{OTHER_COLOR};font-size:1.1em">●</span> Other species ({others})')
    st.markdown(" &nbsp;&nbsp; ".join(legend), unsafe_allow_html=True)

    notes = [f"{len(shown):,} observations on the map."]
    if total_results and total_results > len(records):
        notes.append(f"The newest {len(records):,} of {total_results:,} matching observations were loaded.")
    if n_obscured and not show_obscured:
        notes.append(f"{n_obscured} hidden because their location is obscured.")
    st.caption(" ".join(notes))
