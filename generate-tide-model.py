import glob
import os

from scipy.spatial import cKDTree

from scripts import eot20, natural_earth, noaa, ticon, tide_gauges, tides
from scripts.geo_points import Field, GeoPointFormat
from scripts.operators import (
    process,
    Crop,
    FlipY,
    ShiftX,
    ReplaceInvalid,
    RemoveOceans,
    PolarToCartesian,
    CartesianToPolar,
    Quadtree,
    HilbertOrder,
    CondenseLabels,
    SnapToNeighbors,
    RelativeToReference,
    ReplaceFromNearest,
    Sqrt,
    LabelIndices,
    SplitProcessing,
    Normalize,
    Replace,
    Stretch,
    Type,
    Save,
)
import numpy as np

# INPUT
# The number of cells in the model, which sets its size (about 19 bytes per cell in total)
cell_budget = 22000
# Cells start at the base size and are split in half down to the min size where the tide varies more between neighbors
base_degrees = 1.0
min_degrees = 0.25

######## Program, don't modify ########
constituents = [
    "J1",
    "K1",
    "K2",
    "M2",
    "M4",
    "MF",
    "MM",
    "N2",
    "O1",
    "Q1",
    "S2",
    "SA",
    "SSA",
]

invalid_value = 100000
# EOT20's fit fails at some pixels in rivers and estuaries (e.g. the St. Lawrence and Amazon), where it has tides of
# up to 46 m. S1 and T2 are only a few cm in reality, so pixels where either is larger than this (cm) are failures.
max_solar_amplitude = 20
# The constituents that are still usable at those pixels, the rest are taken from the closest pixel that did not fail
constituents_unaffected_by_failures = ["M2", "M4", "N2", "O1"]
# The smallest phasor magnitude (cm) to measure the change in tide between cells against
error_floor = 10
# Tide values are replaced by a neighbor's when it changes the tide at that cell by less than this fraction, which makes
# the model compress better (higher values compress better but are less accurate)
snap_tolerance = 0.01
# The width of the images that hold the cells (this needs to be less than 255)
final_width = 128
# Constituents stored as their ratio to a larger constituent of the same kind, which varies less between cells, so it
# is more precise and compresses better
references = {"N2": "M2", "K2": "S2", "J1": "K1", "Q1": "O1"}
# The largest ratio of a constituent to its reference
max_ratio = 4.0
# Constituents that barely change the time of a tide are stored with fewer levels
low_precision = ["MF", "MM", "SA", "SSA"]
low_precision_levels = 63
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
# The size of all of the tide files, which as many gauges as fit are stored to use
model_budget_bytes = 300_000
# TICON-4 gauges with an M2 plus K1 amplitude (cm) below this are not used, since the times of tides this small are
# mostly noise
min_ticon_tide_cm = 10.0
# Gauges closer than this are the same gauge
duplicate_gauge_km = 1.0
# How much more an improvement at a US gauge counts when choosing which gauges to store, since most users are there
us_weight = 2.0
# Gauges closer than this share the weight of one when choosing, so crowded harbors don't crowd out other coasts
crowded_gauge_km = 10.0
# The smallest M2 plus K1 amplitude (cm) at which the time of the tide fully counts when choosing
meaningful_tide_cm = 20.0
# The constituents that are stored as the ratio of the gauge's tide to the model's
corrected_constituents = ["M2", "K1", "S2", "N2", "O1", "K2"]
# The shallow water constituents, which the model has poorly or not at all, are stored as the gauge's own tide relative
# to its M2 amplitude and to the phase of the constituents that combine to make them (their M2 and K1 multiples)
overtides = {"M4": (2, 0), "MS4": (2, 0), "MN4": (2, 0), "M6": (3, 0), "MK3": (1, 1)}
# The largest ratio of an overtide's amplitude to the gauge's M2
max_overtide = 0.5
# The number of steps each stored gauge value is rounded to (even, so a ratio of 1 and a phase of 0 are exact)
correction_levels = 64
# The largest ratio of a gauge's tide to the model's
max_correction = 4.0
# The app applies the corrections of this many of the closest gauges, weighted by 1 / distance^2 and scaled by
# exp(-(distance to the closest / taper)^2)
correction_neighbors = 4
# The app looks this many tapers away for gauges (SEARCH_TAPERS in TideGaugeCorrections.kt)
correction_search_tapers = 2
correction_taper_km = 80

natural_earth.download()
eot20.download()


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


failed = (load_grid("S1", 0)[0] > max_solar_amplitude) | (load_grid("T2", 0)[0] > max_solar_amplitude)

# Load the amplitude and phase of each constituent as a phasor (x, y), so cells can be averaged
phasors = []
for constituent in constituents:
    replace_failures = [ReplaceFromNearest(failed, invalid_value)]
    images, _ = process(
        load_grid(constituent, invalid_value),
        # all_touched keeps the ocean around islands smaller than a pixel
        RemoveOceans(dilation=5, replacement=invalid_value, all_touched=True),
        PolarToCartesian(invalid_value),
        *([] if constituent in constituents_unaffected_by_failures else replace_failures),
        Type(np.float32),
    )
    phasors.extend(images)

# Cells are base_degrees where the tide varies slowly and are split in half, down to min_degrees, where it varies more.
# The cells are ordered along a curve so neighboring cells are next to each other, which helps the model compress.
degrees_per_pixel = 360 / phasors[0].shape[1]
labels, _ = process(
    phasors,
    Quadtree(
        round(base_degrees / degrees_per_pixel),
        round(min_degrees / degrees_per_pixel),
        cell_budget,
        invalid_value,
        reference_floor=error_floor,
    ),
    HilbertOrder(),
    show_progress=True,
)

# Set each cell to the average of the source cells it covers
reference_indices = {constituents.index(c): constituents.index(r) for c, r in references.items()}
cells, _ = process(
    phasors,
    CondenseLabels(labels[0], final_width, invalid_value),
    CartesianToPolar(invalid_value),
    RelativeToReference(reference_indices, max_ratio, invalid_value),
    SnapToNeighbors(snap_tolerance, invalid_value, reference_indices),
)
del phasors
amplitudes = cells[0::2]
phases = cells[1::2]
levels = [low_precision_levels if c in low_precision else 255 for c in constituents]

# Maps each pixel to its cell
process(
    labels,
    LabelIndices(final_width),
    Save("output/tides/tide-indices-{range}.webp", group=2),
)

# Amplitudes are stored as the square root of the amplitude divided by the max amplitude of each constituent (stored
# in the app), which keeps more precision for small tides
amplitudes, amplitude_results = process(
    amplitudes,
    Replace(invalid_value),
    Sqrt(),
    SplitProcessing(Normalize(0.0, invalid_value=None)),
)
amplitudes = [process([a], Stretch(a=level, b=0))[0][0] for a, level in zip(amplitudes, levels)]
process(amplitudes, Save("output/tides/tide-amplitudes-{range}.webp", group=3))

phases, _ = process(phases, Normalize(-180.0, 180.0, invalid_value), Replace(invalid_value))
phases = [process([p], Stretch(a=level, b=0))[0][0] for p, level in zip(phases, levels)]
process(phases, Save("output/tides/tide-phases-{range}.webp", group=3))

max_amplitudes = [
    float(data[0]["maximum"]) ** 2 for data in amplitude_results.of(SplitProcessing)["data"]
]

######## Gauge corrections ########
# How the tides that tide gauges measure differ from the ones the model has at each gauge, which the app applies near
# the gauges. Global models are least accurate in bays and estuaries, where most gauges are.
# NOAA's stations are first, so they are kept over TICON gauges at the same place
_, noaa_latitudes, noaa_longitudes, noaa_phasors = noaa.load_harmonic_constants(tide_gauges.CONSTITUENTS)
ticon.download()
_, ticon_countries, ticon_latitudes, ticon_longitudes, ticon_phasors = ticon.load(
    tide_gauges.CONSTITUENTS, ignored_ticon_gauges
)
has_tide = np.abs(ticon_phasors["M2"]) + np.abs(ticon_phasors["K1"]) >= min_ticon_tide_cm
ticon_countries, ticon_latitudes, ticon_longitudes = (
    ticon_countries[has_tide], ticon_latitudes[has_tide], ticon_longitudes[has_tide]
)
ticon_phasors = {c: p[has_tide] for c, p in ticon_phasors.items()}
gauge_latitudes = np.concatenate([noaa_latitudes, ticon_latitudes])
gauge_longitudes = np.concatenate([noaa_longitudes, ticon_longitudes])
is_us = np.concatenate([np.ones(len(noaa_latitudes), bool), ticon_countries == "USA"])
gauge_phasors = {c: np.concatenate([noaa_phasors[c], ticon_phasors[c]]) for c in tide_gauges.CONSTITUENTS}

model = tides.decode_cells(
    [a.ravel() for a in amplitudes],
    [p.ravel() for p in phases],
    max_amplitudes,
    levels,
    reference_indices,
)


def correction_ratio(measured, modeled):
    ratio = measured / modeled if abs(modeled) > 1e-6 and abs(measured) > 0 else 1
    return np.clip(abs(ratio), 1 / max_correction, max_correction) * np.exp(1j * np.angle(ratio))


def relative_overtide(i, constituent):
    m2, k1 = gauge_phasors["M2"][i], gauge_phasors["K1"][i]
    m2_multiple, k1_multiple = overtides[constituent]
    amplitude = min(abs(gauge_phasors[constituent][i]) / abs(m2), max_overtide)
    phase = np.angle(gauge_phasors[constituent][i]) - m2_multiple * np.angle(m2) - k1_multiple * np.angle(k1)
    return amplitude * np.exp(1j * phase)


usable = [i for i in range(len(gauge_latitudes)) if abs(gauge_phasors["M2"][i]) > 0]
gauge_labels = {i: tides.nearest_label(labels[0], gauge_latitudes[i], gauge_longitudes[i]) for i in usable}
usable = np.array([i for i in usable if gauge_labels[i] is not None])
usable = usable[tides.without_nearby(gauge_latitudes[usable], gauge_longitudes[usable], duplicate_gauge_km)]

latitudes, longitudes, is_us = gauge_latitudes[usable], gauge_longitudes[usable], is_us[usable]
measured = np.stack([gauge_phasors[c][usable] for c in tide_gauges.CONSTITUENTS], 1)
modeled = np.zeros_like(measured)
for column, c in enumerate(constituents):
    modeled[:, tide_gauges.CONSTITUENTS.index(c)] = model[[gauge_labels[i] - 1 for i in usable], column]
gauge_values = {
    c: np.array([correction_ratio(gauge_phasors[c][i], model[gauge_labels[i] - 1, constituents.index(c)]) for i in usable])
    for c in corrected_constituents
}
gauge_values.update({c: np.array([relative_overtide(i, c) for i in usable]) for c in overtides})

crowd = cKDTree(tides.to_unit_vectors(latitudes, longitudes))
crowd_chord = 2 * np.sin(crowded_gauge_km / 2 / tides.EARTH_RADIUS_KM)
neighbor_counts = crowd.query_ball_point(tides.to_unit_vectors(latitudes, longitudes), crowd_chord, return_length=True)
tide_size = np.abs(measured[:, tide_gauges.CONSTITUENTS.index("M2")]) + np.abs(
    measured[:, tide_gauges.CONSTITUENTS.index("K1")]
)
point_weights = np.where(is_us, us_weight, 1.0) * np.clip(tide_size / meaningful_tide_cm, 0.2, 1) / neighbor_counts

order = tide_gauges.rank(
    latitudes,
    longitudes,
    measured,
    tide_gauges.Corrector(
        modeled,
        {c: gauge_values[c] for c in corrected_constituents},
        {c: gauge_values[c] for c in overtides},
        overtides,
        correction_taper_km,
    ),
    point_weights,
    correction_neighbors,
    correction_search_tapers * correction_taper_km,
    always_kept=len(usable) // 2,
)

log_ratio = np.log(max_correction)
fields = []
field_values = {}
for c in corrected_constituents + list(overtides):
    name = c.lower()
    if c in overtides:
        # The square root keeps more precision for small overtides
        amplitude = Field(f"{name}_root_amplitude", bytes=1, step=np.sqrt(max_overtide) / correction_levels)
        field_values[amplitude.name] = np.sqrt(np.abs(gauge_values[c]))
    else:
        amplitude = Field(
            f"{name}_log_amplitude", bytes=1, step=2 * log_ratio / correction_levels, offset=-log_ratio
        )
        field_values[amplitude.name] = np.log(np.abs(gauge_values[c]))
    phase = Field(f"{name}_phase", bytes=1, step=360 / correction_levels, offset=-180)
    field_values[phase.name] = np.degrees(np.angle(gauge_values[c]))
    fields += [amplitude, phase]

correction_format = GeoPointFormat(
    cell_degrees=5,
    decimals=2,
    fields=tuple(fields),
    properties={"type": "tide_corrections", "taper_km": correction_taper_km, "neighbors": correction_neighbors},
)
model_bytes = sum(os.path.getsize(path) for path in glob.glob("output/tides/*.webp"))
data, gauge_count = correction_format.fit(
    latitudes[order],
    longitudes[order],
    {name: values[order] for name, values in field_values.items()},
    model_budget_bytes - model_bytes,
)
with open("output/tides/tide-corrections.tsgeo", "wb") as f:
    f.write(data)


def kotlin_name(constituent):
    return f"TideConstituent.{'TWO_N2' if constituent == '2N2' else constituent}"


print()
print(f"Gauge corrections: {gauge_count} of {len(order)} ({len(data)} bytes, {model_bytes + len(data)} in total)")
print()
print("    private val storedConstituents = listOf(")
for c, maximum, level in zip(constituents, max_amplitudes, levels):
    reference = f", reference = {kotlin_name(references[c])}" if c in references else ""
    levels_text = f", levels = {level}" if level != 255 else ""
    print(f"        StoredConstituent({kotlin_name(c)}, {maximum}{levels_text}{reference}),")
print("    )")
