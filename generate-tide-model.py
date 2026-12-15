import os

import numpy as np
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from scripts import eot20, natural_earth, noaa, ticon, tide_gauges, tide_points, tides
from scripts.geo_points import Field, GeoPointFormat
from scripts.operators import (
    process,
    Crop,
    FlipY,
    ShiftX,
    ReplaceInvalid,
    RemoveOceans,
    PolarToCartesian,
    ReplaceFromNearest,
    Type,
)

# INPUT
# The size of the model file
model_budget_bytes = 215_000
# EOT20 points are only stored where the closest gauge is farther than this (km)
gauge_coverage_km = 50.0
# EOT20 points closer than this are the same point (km)
eot20_spacing_km = 5.0
# EOT20 points farther than this from land (in 0.125 degree pixels) are not stored, since the app is used on land
max_distance_to_land_pixels = 2.0
# A gauge is dropped if the other gauges predict the times of its tides to within this many hours on average, and one is
# within the gauge coverage distance (NOAA's stations are never dropped)
gauge_max_error_hours = 0.1
# The app interpolates the tide at a location from this many of the closest points within the search distance (km),
# weighted by 1 / distance^distance_power
neighbors = 4
distance_power = 3
search_km = 200
# River gauges are only used for locations within this distance (km), since the tide changes quickly along a river and
# a river gauge says little about the nearby coast
river_reach_km = 25
# River gauges farther than this from every coastal gauge are not stored, since they are too far inland to matter (km)
max_river_inland_km = 100

######## Program, don't modify ########
# The EOT20 constituents that the model has for every point
eot20_constituents = ["J1", "K1", "K2", "M2", "M4", "MF", "MM", "N2", "O1", "Q1", "S2", "SA", "SSA"]
# Constituents only gauges have (shallow water ones the EOT20 grid does not have)
gauge_only_constituents = ["MS4", "MN4", "M6", "MK3"]
stored = ["M2", "S2", "N2", "K2", "K1", "O1", "Q1", "J1", "M4"] + gauge_only_constituents + ["MF", "MM", "SA", "SSA"]
# Constituents stored as their ratio to a larger constituent of the same kind, which varies less between points
references = {"N2": "M2", "K2": "S2", "J1": "K1", "Q1": "O1"}
# The largest ratio of a constituent to its reference
max_ratio = 4.0
# Constituents that barely change the time of a tide are stored with fewer levels
low_precision = ["MF", "MM", "SA", "SSA"]
low_precision_levels = 63

invalid_value = 100000
# EOT20's fit fails at some pixels in rivers and estuaries (e.g. the St. Lawrence and Amazon), where it has tides of
# up to 46 m. S1 and T2 are only a few cm in reality, so pixels where either is larger than this (cm) are failures.
max_solar_amplitude = 20
# The constituents that are still usable at those pixels, the rest are taken from the closest pixel that did not fail
constituents_unaffected_by_failures = ["M2", "M4", "N2", "O1"]
# TICON-4 gauges to skip: within 5 km of an official prediction station (June 2025, checked in Canada, Japan, and the
# Netherlands), the model corrected by the gauge was over 5 minutes worse than the model alone, or the gauge differs
# from the model by over 30 minutes and has no official station to verify it. Hong Kong's gauges are about an hour off
# from the Hong Kong Observatory's predictions.
ignored_ticon_gauges = [
    "amaliahaven-amlahvn-nld-rws", "antwerpen_prosperpolder-antwppppdr-nld-rws",
    "bergen_op_zoom_noord-bergoznd-nld-rws_hist", "brouwersdam_buiten-brouwdbtn-nld-rws_hist",
    "brouwershaven-brouwhvn-nld-rws_hist", "brouwershavensche_gat_08-brouwhvsgt08-nld-rws",
    "brouwershavensche_gat_punt_02-brouwhvsgt02-nld-rws", "bruinisse_zijpe-bruinse-nld-rws_hist",
    "burghsluis-burghss-nld-rws_hist", "cadzand-cadzd-nld-rws", "cadzand-cadzd-nld-rws_hist",
    "cadzandtg-cad-nld-cmems", "canoe_pass_bc-7603-can-meds", "cape_dor-240-can-meds",
    "capelse_veer-capsvr-nld-rws_hist", "chicoutimi-3480-can-meds", "colijnsplaat-colpt-nld-rws_hist",
    "deeneplaat-deenpt-nld-rws_hist", "estuaire_de_la_saint_charles-3246-can-meds", "euro_platform-eurpfm-nld-rws",
    "f3platformtg-f3p-nld-cmems", "ferndale_wash-7564-can-meds", "forteau_bay-2590-can-meds",
    "gagetown-105-can-meds", "goidschalxoord-goidsod-nld-rws", "haringvlietsluizen_binnen-harvszbnn-nld-rws_hist",
    "hedel-hedl-nld-rws_hist", "herwijnen-herwnn-nld-rws_hist", "hoek_van_holland-hoekvhld-nld-rws_hist",
    "hoekvanhollandtg-hoe-nld-cmems", "ijmuiden_buitenhaven-ijmdbthvn-nld-rws",
    "ijmuiden_noordersluis-ijmdndss-nld-rws_hist", "ijmuiden_stroommeetpaal-ijmdsmpl-nld-rws",
    "indiantown-75-can-meds", "iqaluit-4140-can-meds", "jaarsveld-jaarsvd-nld-rws_hist",
    "k13a_platform-k13apfm-nld-rws", "kop_van_het_land-kopvhld-nld-rws_hist", "krammer-krammr-nld-rws_hist",
    "krammersluizen_west-krammszwt-nld-rws_hist", "l91tg-l91-nld-cmems", "lichteiland_goeree-lichtelgre-nld-rws",
    "lichteiland_goeree-lichtelgre-nld-rws_hist", "liverpool-440-can-meds",
    "maasmond_stroommeetpaal-maasmsmpl-nld-rws", "maeslantkering_zeezijde-maeslkrzzde-nld-rws",
    "marollegat-marlgt-nld-rws", "middelharnis-middhns-nld-rws_hist", "north_cormorant-northcmrt-nld-rws",
    "oak_point-96-can-meds", "oosterschelde_11-oostsde11-nld-rws", "oosterschelde_13-oostsde13-nld-rws",
    "oosterschelde_14-oostsde14-nld-rws", "oosterschelde_15-oostsde15-nld-rws", "oranjezon-orjzn-nld-rws_hist",
    "oude_westereems-oudwtes-nld-rws_hist", "patos_island_wa-7505-can-meds", "petten_zuid-pettzd-nld-rws",
    "platform_f16_a-f16-nld-rws", "platform_j6-j6-nld-rws", "point_grey_bc-7635-can-meds",
    "pointe_au_pic-3045-can-meds", "port_alfred-3460-can-meds", "port_elgin-1785-can-meds",
    "port_saint_francois-3365-can-meds", "puttershoek-putthk-nld-rws_hist", "roompot_buiten-roompbtn-nld-rws_hist",
    "roompotbuitentg-roo-nld-cmems", "s_gravendeel-gravdl-nld-rws_hist", "s_gravendeel_haven-gravdhvn-nld-rws_hist",
    "sakai-ma53-jpn-jodc_jma", "schaar_van_de_noord-schaarvdnd-nld-rws", "scheveningen-schevngn-nld-rws",
    "sekiu_clallam_bay_wa-7037-can-meds", "simonshaven-simhvn-nld-rws_hist",
    "sint_annaland_haven_steiger-sintanlhvsgr-nld-rws", "sliedrecht-sliedt-nld-rws_hist",
    "spijkenisse-spijknse-nld-rws", "stanovan_bc-7747-can-meds", "stavenisse-stavnse-nld-rws",
    "stavenisse-stavnse-nld-rws_hist", "steenbergse_sas-steenbsss-nld-rws_hist",
    "stellendam_buiten-stelldbtn-nld-rws", "streefkerk-streefkk-nld-rws_hist",
    "suurhofbrug_noordzijde-suurhbnzde-nld-rws", "tappi-hd27-jpn-jodc_jcg", "terneuzen-ternzn-nld-rws",
    "terschelling_noordzee-terslnze-nld-rws", "texel_noordzee-texnze-nld-rws_hist", "vieux_quebec-3248-can-meds",
    "vlissingen-vlis-nld-rws", "walsoorden-walsodn-nld-rws", "west_dipper_harbour-46-can-meds",
    "westfield_beach-89-can-meds", "westkapelle-westkple-nld-rws", "zeelandbrug_noord-zeelbnd-nld-rws",
    "zierikzee-zierze-nld-rws_hist", "zuidland-zuidld-nld-rws_hist", "zuidoord-zuidod-nld-rws_hist",
    "hong_kong-329-hkg-uhslc_fd", "hong_kong-329a-hkg-uhslc_rq", "hong_kong-329b-hkg-uhslc_rq",
]
# TICON-4 gauges with an M2 plus K1 amplitude (cm) below this are not used, since the times of tides this small are
# mostly noise
min_ticon_tide_cm = 10.0
# Gauges closer than this are the same gauge
duplicate_gauge_km = 1.0
# A TICON-4 gauge is modern if its record ended in this year or later and it is not from GESLA's data archaeology
# (digitized paper records, whose clocks are unverified). NOAA's stations are always modern. Modern gauges are kept over
# historical ones where gauges are merged, and a historical gauge is dropped if a modern gauge is within this distance (km)
modern_from_year = 2000
historical_drop_km = 5.0
# A TICON-4 gauge is dropped if its M2 tide is off by more than this many minutes from the tide of the gauges around it
# (within this distance in km, at most 6) when they agree with each other within the spread (minutes). It needs this
# much M2 (cm), since the time of a tiny tide means little. NOAA's stations are never dropped, but count as neighbors.
outlier_radius_km = 5.0
outlier_min_minutes = 15.0
outlier_max_neighbor_spread_minutes = 5.0
outlier_min_m2_cm = 20.0

natural_earth.download()
eot20.download()
ticon.download()


def load_grid(constituent, invalid):
    images, _ = process(
        eot20.load(constituent),
        ReplaceInvalid(invalid),
        # The source grid includes the -90 degree row and a duplicate 360 degree column
        Crop(top=1, right=1),
        ShiftX(0.5, True),
        FlipY(),
    )
    return images


def pixels_near_land():
    """The pixel indices (rows, columns) of ocean pixels within max_distance_to_land_pixels of land."""
    amplitude = eot20.load("M2")[0]
    ocean = np.asarray(~np.ma.getmaskarray(amplitude))[1:, :-1]
    ocean = np.roll(ocean, ocean.shape[1] // 2, axis=1)[::-1]
    return distance_transform_edt(ocean)


failed = (load_grid("S1", 0)[0] > max_solar_amplitude) | (load_grid("T2", 0)[0] > max_solar_amplitude)
distance_to_land = pixels_near_land()

eot20_grids = {}
for constituent in eot20_constituents:
    replace_failures = [ReplaceFromNearest(failed, invalid_value)]
    images, _ = process(
        load_grid(constituent, invalid_value),
        # all_touched keeps the ocean around islands smaller than a pixel
        RemoveOceans(dilation=5, replacement=invalid_value, all_touched=True),
        PolarToCartesian(invalid_value),
        *([] if constituent in constituents_unaffected_by_failures else replace_failures),
        Type(np.float32),
    )
    eot20_grids[constituent] = images
valid = eot20_grids["M2"][0] != invalid_value
rows, columns = np.nonzero(valid & (distance_to_land <= max_distance_to_land_pixels))
degrees_per_pixel = 360 / valid.shape[1]
eot20_latitudes = 90 - (rows + 0.5) * degrees_per_pixel
eot20_longitudes = -180 + (columns + 0.5) * degrees_per_pixel
eot20_phasors = {
    c: eot20_grids[c][0][rows, columns].astype(np.complex128) + 1j * eot20_grids[c][1][rows, columns]
    for c in eot20_constituents
}
del eot20_grids

######## Gauges ########
# NOAA's stations are first, so they are kept over TICON-4 gauges at the same place
noaa_ids, noaa_latitudes, noaa_longitudes, noaa_phasors = noaa.load_harmonic_constants(tide_gauges.CONSTITUENTS)
ticon_names, _, ticon_latitudes, ticon_longitudes, ticon_phasors = ticon.load(
    tide_gauges.CONSTITUENTS, ignored_ticon_gauges
)
noaa_names = np.array([f"noaa-{i}" for i in noaa_ids])

outliers, outlier_minutes = tide_points.find_outliers(
    np.concatenate([noaa_latitudes, ticon_latitudes]),
    np.concatenate([noaa_longitudes, ticon_longitudes]),
    np.concatenate([noaa_phasors["M2"], ticon_phasors["M2"]]),
    np.concatenate([np.array(noaa_ids), tide_points.station_ids(ticon_names)]),
    np.arange(len(noaa_latitudes), len(noaa_latitudes) + len(ticon_latitudes)),
    outlier_radius_km,
    outlier_max_neighbor_spread_minutes,
    outlier_min_minutes,
    outlier_min_m2_cm,
)
outliers = outliers - len(noaa_latitudes)
print(f"\nTICON-4 gauges dropped as outliers of the gauges around them: {len(outliers)}")
for i, minutes in zip(outliers, outlier_minutes):
    print(f"    {ticon_names[i]} ({ticon_latitudes[i]:.4f}, {ticon_longitudes[i]:.4f}): {minutes:+.0f} min")

has_tide = np.abs(ticon_phasors["M2"]) + np.abs(ticon_phasors["K1"]) >= min_ticon_tide_cm
has_tide[outliers] = False
ticon_end_years, ticon_from_archive = ticon.record_info(ticon_names[has_tide])
gauge_names = np.concatenate([noaa_names, ticon_names[has_tide]])
gauge_latitudes = np.concatenate([noaa_latitudes, ticon_latitudes[has_tide]])
gauge_longitudes = np.concatenate([noaa_longitudes, ticon_longitudes[has_tide]])
gauge_phasors = {
    c: np.concatenate([noaa_phasors[c], ticon_phasors[c][has_tide]]) for c in tide_gauges.CONSTITUENTS
}
gauge_is_modern = np.concatenate(
    [np.ones(len(noaa_latitudes), bool), (ticon_end_years >= modern_from_year) & ~ticon_from_archive]
)

# Modern gauges first (a stable sort, so each group keeps NOAA's stations and then the longest records first)
modern_first = np.argsort(~gauge_is_modern, kind="stable")
gauge_names, gauge_latitudes, gauge_longitudes = (
    gauge_names[modern_first], gauge_latitudes[modern_first], gauge_longitudes[modern_first]
)
gauge_phasors = {c: p[modern_first] for c, p in gauge_phasors.items()}
gauge_is_modern = gauge_is_modern[modern_first]
has_modern_nearby = tide_points.within_km_of(
    gauge_latitudes, gauge_longitudes,
    gauge_latitudes[gauge_is_modern], gauge_longitudes[gauge_is_modern],
    historical_drop_km,
)
superseded = np.nonzero(~gauge_is_modern & has_modern_nearby)[0]
print(f"\nHistorical gauges dropped for a modern gauge within {historical_drop_km:g} km: {len(superseded)}")
for i in superseded:
    print(f"    {gauge_names[i]} ({gauge_latitudes[i]:.4f}, {gauge_longitudes[i]:.4f})")
current = np.setdiff1d(np.arange(len(gauge_names)), superseded)

usable = current[np.abs(gauge_phasors["M2"][current]) > 0]
usable = usable[tides.without_nearby(gauge_latitudes[usable], gauge_longitudes[usable], duplicate_gauge_km)]
gauge_latitudes, gauge_longitudes = gauge_latitudes[usable], gauge_longitudes[usable]
gauge_phasors = {c: p[usable] for c, p in gauge_phasors.items()}


def stack(phasors_by_constituent, count):
    return np.stack(
        [phasors_by_constituent.get(c, np.zeros(count, np.complex128)) for c in stored], 1
    )


######## River gauges ########
# Small tides are kept: a river gauge with almost no tide tells the app that the river is not tidal there
_, _, river_latitudes, river_longitudes, river_phasors = ticon.load(
    tide_gauges.CONSTITUENTS, ignored_ticon_gauges, gauge_type="River"
)
coastal_tree = cKDTree(tides.to_unit_vectors(gauge_latitudes, gauge_longitudes))
distance_to_coastal, _ = tide_points.distances_km(coastal_tree, river_latitudes, river_longitudes, 1)
river = np.nonzero((distance_to_coastal > duplicate_gauge_km) & (distance_to_coastal <= max_river_inland_km))[0]
river = river[tides.without_nearby(river_latitudes[river], river_longitudes[river], duplicate_gauge_km)]
river_latitudes, river_longitudes = river_latitudes[river], river_longitudes[river]
river_phasors = {c: p[river] for c, p in river_phasors.items()}


gauge_stored = stack(gauge_phasors, len(gauge_latitudes))
error_columns = [stored.index(c) for c in tide_points.ERROR_CONSTITUENTS]

is_noaa = np.array([name.startswith("noaa-") for name in gauge_names[usable]])
kept = tide_points.drop_redundant_gauges(
    gauge_latitudes, gauge_longitudes, gauge_stored, stored, gauge_max_error_hours, gauge_coverage_km, neighbors, distance_power,
    never_dropped=is_noaa,
)
gauge_latitudes, gauge_longitudes, gauge_stored = gauge_latitudes[kept], gauge_longitudes[kept], gauge_stored[kept]

######## EOT20 points between the gauges ########
gauge_tree = cKDTree(tides.to_unit_vectors(gauge_latitudes, gauge_longitudes))
distance_to_gauge, _ = tide_points.distances_km(gauge_tree, eot20_latitudes, eot20_longitudes, 1)
candidates = np.nonzero(distance_to_gauge > gauge_coverage_km)[0]
candidates = candidates[
    tides.without_nearby(eot20_latitudes[candidates], eot20_longitudes[candidates], eot20_spacing_km)
]
eot20_stored = stack({c: p[candidates] for c, p in eot20_phasors.items()}, len(candidates))

river_stored = stack(river_phasors, len(river_latitudes))
latitudes = np.concatenate([gauge_latitudes, river_latitudes, eot20_latitudes[candidates]])
longitudes = np.concatenate([gauge_longitudes, river_longitudes, eot20_longitudes[candidates]])
phasors = np.concatenate([gauge_stored, river_stored, eot20_stored])
is_river = np.concatenate([np.zeros(len(gauge_latitudes)), np.ones(len(river_latitudes)), np.zeros(len(candidates))])
gauge_count = len(gauge_latitudes) + len(river_latitudes)
order = tide_points.rank_by_predictability(
    latitudes, longitudes, phasors, error_columns, neighbors, distance_power, protected=gauge_count
)
latitudes, longitudes, phasors, is_river = latitudes[order], longitudes[order], phasors[order], is_river[order]

######## Encode ########
maximums = {}
fields = []
values = {}
for i, c in enumerate(stored):
    name = c.lower()
    phasor = phasors[:, i]
    levels = low_precision_levels if c in low_precision else 255
    if c in references:
        reference = phasors[:, stored.index(references[c])]
        has_reference = np.abs(reference) > 0
        ratio = np.where(has_reference, phasor / np.where(has_reference, reference, 1), 0)
        amplitude, maximums[c] = np.minimum(np.abs(ratio), max_ratio), max_ratio
        angle = np.angle(ratio)
    else:
        amplitude, angle = np.abs(phasor), np.angle(phasor)
        maximums[c] = float(amplitude.max())
    fields.append(Field(f"{name}_amplitude", bytes=1, step=1 / levels, delta=True))
    values[f"{name}_amplitude"] = np.sqrt(amplitude / maximums[c])
    fields.append(Field(f"{name}_phase", bytes=1, step=360 / (levels + 1), offset=-180, delta=True))
    values[f"{name}_phase"] = np.degrees(angle)

fields.append(Field("river", bytes=1))
values["river"] = is_river

model_format = GeoPointFormat(
    cell_degrees=5,
    steps_per_degree=100,
    fields=tuple(fields),
    properties={
        "type": "tide_model",
        "neighbors": neighbors,
        "distance_power": distance_power,
        "search_km": search_km,
        "river_reach_km": river_reach_km,
    },
)
data, point_count = model_format.fit(
    latitudes, longitudes, values, model_budget_bytes
)
os.makedirs("output/tides", exist_ok=True)
for old in os.listdir("output/tides"):
    if old.startswith("tide-") and old != "tide-model.tsgeo":
        os.remove(f"output/tides/{old}")
with open("output/tides/tide-model.tsgeo", "wb") as f:
    f.write(data)


def kotlin_name(constituent):
    return f"TideConstituent.{'TWO_N2' if constituent == '2N2' else constituent}"


print()
print(
    f"Tide model: {point_count} points ({gauge_count} gauges, {len(river_latitudes)} of them on rivers, {point_count - gauge_count} EOT20 points) in "
    f"{len(data)} bytes"
)
print()
print("    private val storedConstituents = listOf(")
for c in stored:
    reference = f", reference = {kotlin_name(references[c])}" if c in references else ""
    levels_text = f", levels = {low_precision_levels}" if c in low_precision else ""
    print(f"        StoredConstituent({kotlin_name(c)}, {maximums[c]}{levels_text}{reference}),")
print("    )")
