from scripts import eot20, natural_earth, noaa, ticon, tides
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
    Sqrt,
    LabelIndices,
    ReplaceLargeValues,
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
    "2N2",
    "J1",
    "K1",
    "K2",
    "M2",
    "M4",
    "MF",
    "MM",
    "N2",
    "O1",
    "P1",
    "Q1",
    "S1",
    "S2",
    "SA",
    "SSA",
    "T2",
]

invalid_value = 100000
# Amplitudes (cm) above this are too large to store in the images, so they are listed separately
large_amplitude_threshold = 500
# The smallest phasor magnitude (cm) to measure the change in tide between cells against
error_floor = 10
# Tide values are replaced by a neighbor's when it changes the tide at that cell by less than this fraction, which makes
# the model compress better (higher values compress better but are less accurate)
snap_tolerance = 0.01
# The width of the images that hold the cells (this needs to be less than 255)
final_width = 128
# Constituents stored as their ratio to a larger constituent of the same kind, which varies less between cells, so it
# is more precise and compresses better
references = {"N2": "M2", "2N2": "N2", "K2": "S2", "T2": "S2", "P1": "K1", "J1": "K1", "Q1": "O1"}
# The largest ratio of a constituent to its reference
max_ratio = 4.0
# Constituents that barely change the time of a tide are stored with fewer levels
low_precision = ["MF", "MM", "S1", "SA", "SSA"]
low_precision_levels = 63
# TICON-4 gauges are only used in countries whose official tide predictions could verify them (NOAA's own stations
# are used in the US): Canada (CHS), Japan (JMA), and the Netherlands (Rijkswaterstaat). Hong Kong's gauge was checked
# but is about an hour off from the Hong Kong Observatory's predictions.
ticon_countries = ["CAN", "JPN", "NLD"]
# TICON-4 gauges to skip: within 5 km of an official prediction station (June 2025), the model corrected by the gauge
# was over 5 minutes worse than the model alone, or the gauge differs from the model by over 30 minutes and has no
# official station to verify it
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
]
# Gauges closer than this are the same gauge
duplicate_gauge_km = 1.0
# Gauges closer than this are merged, which makes the corrections smaller with little loss of accuracy
merge_gauge_km = 5.0
# The largest ratio of a gauge's tide to the model's
max_correction = 4.0
# The app applies the corrections of this many of the closest gauges, scaled by exp(-distance / taper)
correction_neighbors = 4
correction_taper_km = 50

natural_earth.download()
eot20.download()

# Load the amplitude and phase of each constituent as a phasor (x, y), so cells can be averaged
phasors = []
for constituent in constituents:
    images, _ = process(
        eot20.load(constituent),
        ReplaceInvalid(invalid_value),
        # The source grid includes the -90 degree row and a duplicate 360 degree column
        Crop(top=1, right=1),
        ShiftX(0.5, True),
        FlipY(),
        # all_touched keeps the ocean around islands smaller than a pixel
        RemoveOceans(dilation=5, replacement=invalid_value, all_touched=True),
        PolarToCartesian(invalid_value),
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
    SnapToNeighbors(snap_tolerance, invalid_value, large_amplitude_threshold, reference_indices),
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
    ReplaceLargeValues(large_amplitude_threshold, invalid_value=invalid_value),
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

# Values are (row, column, amplitude), but the app looks them up by (x, y)
large_amplitudes = [
    (constituent, column, row, int(amplitude))
    for constituent, values in zip(constituents, amplitude_results.of(ReplaceLargeValues)["large_values"])
    for row, column, amplitude in values
]

######## Gauge corrections ########
# The ratio of the M2 and K1 tides that tide gauges measure to the ones the model has at each gauge, which the app
# applies near the gauges. Global models are least accurate in bays and estuaries, where most gauges are.
_, gauge_latitudes, gauge_longitudes, gauge_phasors = noaa.load_harmonic_constants(["M2", "K1"])
ticon.download()
_, ticon_latitudes, ticon_longitudes, ticon_phasors = ticon.load(["M2", "K1"], ticon_countries, ignored_ticon_gauges)
# TICON gauges which are not NOAA stations
is_new = tides.distance_km(ticon_latitudes, ticon_longitudes, gauge_latitudes, gauge_longitudes) > duplicate_gauge_km
gauge_latitudes = np.concatenate([gauge_latitudes, ticon_latitudes[is_new]])
gauge_longitudes = np.concatenate([gauge_longitudes, ticon_longitudes[is_new]])
gauge_phasors = {c: np.concatenate([gauge_phasors[c], ticon_phasors[c][is_new]]) for c in gauge_phasors}

is_kept = np.abs(gauge_phasors["M2"]) > 0

model = tides.decode_cells(
    [a.ravel() for a in amplitudes],
    [p.ravel() for p in phases],
    max_amplitudes,
    levels,
    reference_indices,
    [
        (constituents.index(c), row * final_width + column, amplitude)
        for c, column, row, amplitude in large_amplitudes
    ],
)

ratio_latitudes, ratio_longitudes, m2_ratios, k1_ratios = [], [], [], []
for i in np.nonzero(is_kept)[0]:
    label = tides.nearest_label(labels[0], gauge_latitudes[i], gauge_longitudes[i])
    if label is None:
        continue
    ratios = []
    for c in ["M2", "K1"]:
        measured = gauge_phasors[c][i]
        modeled = model[label - 1, constituents.index(c)]
        ratio = measured / modeled if abs(modeled) > 1e-6 and abs(measured) > 0 else 1
        ratios.append(np.clip(abs(ratio), 1 / max_correction, max_correction) * np.exp(1j * np.angle(ratio)))
    ratio_latitudes.append(gauge_latitudes[i])
    ratio_longitudes.append(gauge_longitudes[i])
    m2_ratios.append(ratios[0])
    k1_ratios.append(ratios[1])

ratio_latitudes, ratio_longitudes, (m2_ratios, k1_ratios) = tides.merge_nearby(
    np.array(ratio_latitudes), np.array(ratio_longitudes), [np.array(m2_ratios), np.array(k1_ratios)], merge_gauge_km
)

log_ratio = np.log(max_correction)
correction_format = GeoPointFormat(
    cell_degrees=5,
    decimals=2,
    fields=(
        Field("m2_log_amplitude", bytes=1, step=2 * log_ratio / 255, offset=-log_ratio),
        Field("m2_phase", bytes=1, step=360 / 255, offset=-180),
        Field("k1_log_amplitude", bytes=1, step=2 * log_ratio / 255, offset=-log_ratio),
        Field("k1_phase", bytes=1, step=360 / 255, offset=-180),
    ),
    properties={"type": "tide_corrections", "taper_km": correction_taper_km, "neighbors": correction_neighbors},
)
with open("output/tides/tide-corrections.tsgeo", "wb") as f:
    f.write(
        correction_format.pack(
            ratio_latitudes,
            ratio_longitudes,
            {
                "m2_log_amplitude": np.log(np.abs(m2_ratios)),
                "m2_phase": np.degrees(np.angle(m2_ratios)),
                "k1_log_amplitude": np.log(np.abs(k1_ratios)),
                "k1_phase": np.degrees(np.angle(k1_ratios)),
            },
        )
    )


def kotlin_name(constituent):
    return f"TideConstituent.{'TWO_N2' if constituent == '2N2' else constituent}"


print()
print(f"Gauge corrections: {len(ratio_latitudes)}")
print()
print("    private val storedConstituents = listOf(")
for c, maximum, level in zip(constituents, max_amplitudes, levels):
    reference = f", reference = {kotlin_name(references[c])}" if c in references else ""
    levels_text = f", levels = {level}" if level != 255 else ""
    print(f"        StoredConstituent({kotlin_name(c)}, {maximum}{levels_text}{reference}),")
print("    )")
print()
print("    private val largeAmplitudes = listOf(")
for c, column, row, amplitude in large_amplitudes:
    print(f"        LargeAmplitude({kotlin_name(c)}, {column}, {row}, {float(amplitude)}),")
print("    )")
