"""
Hourly airport observations for training and benchmarking the weather model, saved to source/weather:
- US stations from the Iowa Environmental Mesonet (ASOS), which report sea level pressure to 0.1 hPa
- International stations from NOAA's Integrated Surface Database (ISD) on AWS
"""
import csv
import gzip
import io
import os
import re
import time
import urllib.parse
import urllib.request

from scripts.weather.paths import STATIONS

YEAR_START = "2025-12-01"
YEAR_END = "2026-11-28"
ISD_YEAR = 2024

# WHY: Left out stations whose reports can't label the weather: VHHH, ZBAA and WSSS report nearly one sky cover all
# year, NZQN reports no sky, and HKJK and HTKJ rarely report precipitation for how much falls there
# id, source, station, start, end, description
SERIES = [
    ("PVD", "asos", "PVD", YEAR_START, YEAR_END, "Providence, RI: coastal fronts, nor'easters"),
    ("BUF", "asos", "BUF", YEAR_START, YEAR_END, "Buffalo, NY: lake-effect snow, wind"),
    ("MSP", "asos", "MSP", YEAR_START, YEAR_END, "Minneapolis, MN: continental winter, summer storms"),
    ("SEA", "asos", "SEA", YEAR_START, YEAR_END, "Seattle, WA: marine fronts, drizzle"),
    ("SFO", "asos", "SFO", YEAR_START, YEAR_END, "San Francisco, CA: dry summer, fog, winter storms"),
    ("OKC", "asos", "OKC", YEAR_START, YEAR_END, "Oklahoma City, OK: plains thunderstorms"),
    ("DEN", "asos", "DEN", YEAR_START, YEAR_END, "Denver, CO: high elevation, snow"),
    ("PHX", "asos", "PHX", YEAR_START, YEAR_END, "Phoenix, AZ: desert, monsoon, dust"),
    ("MSY", "asos", "MSY", YEAR_START, YEAR_END, "New Orleans, LA: Gulf storms, hurricanes"),
    ("MIA", "asos", "MIA", YEAR_START, YEAR_END, "Miami, FL: subtropical convection, hurricanes"),
    ("TJSJ", "asos", "TJSJ", YEAR_START, YEAR_END, "San Juan, PR: tropical trade winds"),
    ("PHNL", "asos", "PHNL", YEAR_START, YEAR_END, "Honolulu, HI: tropical trade winds"),
    ("PGUM", "asos", "PGUM", YEAR_START, YEAR_END, "Guam: tropical, typhoons"),
    ("NSTU", "asos", "NSTU", YEAR_START, YEAR_END, "Pago Pago, American Samoa: southern hemisphere tropics"),
    ("PANC", "asos", "PANC", YEAR_START, YEAR_END, "Anchorage, AK: high latitude, snow"),
    ("PABR", "asos", "PABR", YEAR_START, YEAR_END, "Utqiagvik, AK: arctic"),
    ("MSY_IDA_2021", "asos", "MSY", "2021-08-18", "2021-09-03", "Hurricane Ida landfall near New Orleans"),
    ("RSW_IAN_2022", "asos", "RSW", "2022-09-18", "2022-10-03", "Hurricane Ian landfall at Fort Myers"),
    ("TPA_MILTON_2024", "asos", "TPA", "2024-09-30", "2024-10-13", "Hurricane Milton landfall near Tampa"),
    ("EGLL", "isd", "03772099999", None, None, "London, UK: maritime fronts"),
    ("LEMD", "isd", "08221099999", None, None, "Madrid, Spain: Mediterranean plateau"),
    ("ESSA", "isd", "02460099999", None, None, "Stockholm, Sweden: northern Europe, snow"),
    ("BIKF", "isd", "04018016201", None, None, "Keflavik, Iceland: subpolar North Atlantic storms"),
    ("LGAV", "isd", "16716199999", None, None, "Athens, Greece: Mediterranean, dry summer"),
    ("UUEE", "isd", "27515599999", None, None, "Moscow, Russia: continental, cold winter"),
    ("RJTT", "isd", "47671099999", None, None, "Tokyo, Japan: East Asian monsoon, typhoons"),
    ("VIDP", "isd", "42181099999", None, None, "Delhi, India: South Asian monsoon"),
    ("OERK", "isd", "40437099999", None, None, "Riyadh, Saudi Arabia: hot desert"),
    ("HECA", "isd", "62366099999", None, None, "Cairo, Egypt: hot desert"),
    ("YSSY", "isd", "94767099999", None, None, "Sydney, Australia: southern east coast"),
    ("YMML", "isd", "94866099999", None, None, "Melbourne, Australia: southern fronts"),
    ("NZCH", "isd", "93780099999", None, None, "Christchurch, New Zealand: southern westerlies"),
    ("FACT", "isd", "68816099999", None, None, "Cape Town, South Africa: winter rain"),
    ("SAEZ", "isd", "87576099999", None, None, "Buenos Aires, Argentina: southern plains storms"),
    ("SCEL", "isd", "85574099999", None, None, "Santiago, Chile: dry summer, winter fronts"),
    ("DNMM", "isd", "65201099999", None, None, "Lagos, Nigeria: West African monsoon"),
    ("SBEG", "isd", "82111099999", None, None, "Manaus, Brazil: Amazon rainforest"),
    ("YPDN", "isd", "94120099999", None, None, "Darwin, Australia: tropical monsoon, cyclones"),
    ("FIMP", "isd", "61990099999", None, None, "Mauritius: southern Indian Ocean trade winds, cyclones"),
    ("JAC", "asos", "JAC", YEAR_START, YEAR_END, "Jackson Hole, WY: Tetons, mountain snow"),
    ("ASE", "asos", "ASE", YEAR_START, YEAR_END, "Aspen, CO: high Rockies valley"),
    ("FLG", "asos", "FLG", YEAR_START, YEAR_END, "Flagstaff, AZ: high plateau, monsoon thunderstorms"),
    ("TVL", "asos", "TVL", YEAR_START, YEAR_END, "South Lake Tahoe, CA: Sierra Nevada snow"),
    ("BZN", "asos", "BZN", YEAR_START, YEAR_END, "Bozeman, MT: northern Rockies"),
    ("AVL", "asos", "AVL", YEAR_START, YEAR_END, "Asheville, NC: Appalachian ridges, summer storms"),
    ("UIL", "asos", "UIL", YEAR_START, YEAR_END, "Quillayute, WA: Olympic coastal rainforest"),
    ("PAJN", "asos", "PAJN", YEAR_START, YEAR_END, "Juneau, AK: temperate rainforest, fjords"),
    ("PAFA", "asos", "PAFA", YEAR_START, YEAR_END, "Fairbanks, AK: subarctic interior"),
    ("LSZS", "isd", "06630499999", None, None, "Samedan, Switzerland: high Alpine valley"),
    ("LOWI", "isd", "11120099999", None, None, "Innsbruck, Austria: Alpine valley, foehn"),
    ("LFLS", "isd", "07486099999", None, None, "Grenoble, France: western Alps foothills"),
    ("EGPE", "isd", "03059099999", None, None, "Inverness, UK: Scottish Highlands"),
    ("ENTC", "isd", "01025099999", None, None, "Tromso, Norway: arctic coast mountains"),
    ("CYXY", "isd", "71964099999", None, None, "Whitehorse, Canada: Yukon subarctic"),
    ("CYYC", "isd", "71877099999", None, None, "Calgary, Canada: Rockies foothills, chinooks"),
    ("CYYZ", "isd", "71624099999", None, None, "Toronto, Canada: Great Lakes"),
    ("CYWG", "isd", "71852099999", None, None, "Winnipeg, Canada: continental prairie"),
    ("CYHZ", "isd", "71395099999", None, None, "Halifax, Canada: Atlantic coastal storms"),
    ("CYVR", "isd", "71892099999", None, None, "Vancouver, Canada: Pacific coast fronts"),
    ("CYZV", "isd", "71811099999", None, None, "Sept-Iles, Canada: Gulf of St. Lawrence"),
    ("VNKT", "isd", "44454099999", None, None, "Kathmandu, Nepal: Himalayan foothills, monsoon"),
    ("SLLP", "isd", "85201099999", None, None, "La Paz, Bolivia: Andean altiplano"),
    ("SPZO", "isd", "84686099999", None, None, "Cusco, Peru: Andes, wet season storms"),
    ("SEQM", "isd", "84072599999", None, None, "Quito, Ecuador: equatorial Andes"),
    ("SAZS", "isd", "87765099999", None, None, "Bariloche, Argentina: Patagonian Andes"),
    ("YMHB", "isd", "94975099999", None, None, "Hobart, Australia: Tasmanian westerlies"),
    ("VTBS", "isd", "48459099999", None, None, "Bangkok, Thailand: Southeast Asian monsoon"),
    ("RPLL", "isd", "98429099999", None, None, "Manila, Philippines: typhoons, monsoon"),
    ("WIII", "isd", "96749099999", None, None, "Jakarta, Indonesia: equatorial convection"),
    ("VOMM", "isd", "43279099999", None, None, "Chennai, India: northeast monsoon, cyclones"),
    ("GOOY", "isd", "61641099999", None, None, "Dakar, Senegal: Sahel coast, dust"),
    ("FKKD", "isd", "64910099999", None, None, "Douala, Cameroon: equatorial West Africa, heavy rain"),
    ("HAAB", "isd", "63450099999", None, None, "Addis Ababa, Ethiopia: tropical highlands"),
    ("MROC", "isd", "78762099999", None, None, "San Jose, Costa Rica: Central American wet season"),
    ("MMMX", "isd", "76679399999", None, None, "Mexico City, Mexico: high tropical plateau, afternoon storms"),
    ("SKBO", "isd", "80222099999", None, None, "Bogota, Colombia: equatorial Andes plateau"),
    ("YBCS", "isd", "94287099999", None, None, "Cairns, Australia: tropical cyclones"),
    ("NFFN", "isd", "91680099999", None, None, "Nadi, Fiji: South Pacific tropics, cyclones"),
    ("FMMI", "isd", "67083099999", None, None, "Antananarivo, Madagascar: southern tropical highlands"),
    ("FQMA", "isd", "67341099999", None, None, "Maputo, Mozambique: southern Africa coast, cyclones"),
    ("FAPE", "isd", "68842099999", None, None, "Port Elizabeth, South Africa: southern coast, cut-off lows"),
    ("SBGR", "isd", "83075099999", None, None, "Sao Paulo, Brazil: subtropical summer storms"),
    ("SBPA", "isd", "83971099999", None, None, "Porto Alegre, Brazil: southern Brazil fronts"),
    ("SUMU", "isd", "86580099999", None, None, "Montevideo, Uruguay: pamperos, Rio de la Plata"),
    ("SCCI", "isd", "85934099999", None, None, "Punta Arenas, Chile: Patagonian westerlies"),
    ("SAWH", "isd", "87938099999", None, None, "Ushuaia, Argentina: subantarctic"),
    ("YBBN", "isd", "94578099999", None, None, "Brisbane, Australia: subtropical east coast storms"),
    ("YPPH", "isd", "94610099999", None, None, "Perth, Australia: Mediterranean winter fronts"),
    ("NZAA", "isd", "93119099999", None, None, "Auckland, New Zealand: subtropical North Island"),
    ("BOS", "asos", "BOS", YEAR_START, YEAR_END, "Boston, MA: coastal New England, nor'easters"),
    ("BDL", "asos", "BDL", YEAR_START, YEAR_END, "Hartford, CT: inland southern New England"),
    ("ORH", "asos", "ORH", YEAR_START, YEAR_END, "Worcester, MA: New England hills"),
    ("ALB", "asos", "ALB", YEAR_START, YEAR_END, "Albany, NY: Hudson Valley"),
    ("PWM", "asos", "PWM", YEAR_START, YEAR_END, "Portland, ME: northern New England coast"),
    ("BTV", "asos", "BTV", YEAR_START, YEAR_END, "Burlington, VT: Lake Champlain, Green Mountains"),
    ("SYR", "asos", "SYR", YEAR_START, YEAR_END, "Syracuse, NY: Lake Ontario lake-effect snow"),
    ("ERI", "asos", "ERI", YEAR_START, YEAR_END, "Erie, PA: Lake Erie lake-effect snow"),
    ("CLE", "asos", "CLE", YEAR_START, YEAR_END, "Cleveland, OH: Lake Erie south shore"),
    ("GRR", "asos", "GRR", YEAR_START, YEAR_END, "Grand Rapids, MI: Lake Michigan lake-effect snow"),
    ("MKE", "asos", "MKE", YEAR_START, YEAR_END, "Milwaukee, WI: Lake Michigan west shore"),
    ("DLH", "asos", "DLH", YEAR_START, YEAR_END, "Duluth, MN: Lake Superior"),
    ("PIT", "asos", "PIT", YEAR_START, YEAR_END, "Pittsburgh, PA: Appalachian plateau"),
    ("IAD", "asos", "IAD", YEAR_START, YEAR_END, "Dulles, VA: Mid-Atlantic inland"),
    ("ORF", "asos", "ORF", YEAR_START, YEAR_END, "Norfolk, VA: Mid-Atlantic coast"),
    ("ATL", "asos", "ATL", YEAR_START, YEAR_END, "Atlanta, GA: southeastern inland"),
    ("STL", "asos", "STL", YEAR_START, YEAR_END, "St. Louis, MO: central plains"),
    ("RNO", "asos", "RNO", YEAR_START, YEAR_END, "Reno, NV: Sierra Nevada rain shadow"),
    ("SLC", "asos", "SLC", YEAR_START, YEAR_END, "Salt Lake City, UT: Great Salt Lake, basin"),
    ("GEG", "asos", "GEG", YEAR_START, YEAR_END, "Spokane, WA: inland Northwest"),
    ("PDX", "asos", "PDX", YEAR_START, YEAR_END, "Portland, OR: Pacific Northwest valley"),
    ("LAX", "asos", "LAX", YEAR_START, YEAR_END, "Los Angeles, CA: marine layer, dry summer"),
    ("ABQ", "asos", "ABQ", YEAR_START, YEAR_END, "Albuquerque, NM: high desert"),
    ("ZSPD", "isd", "58321199999", None, None, "Shanghai, China: East Asian monsoon coast"),
    ("ZUUU", "isd", "56294099999", None, None, "Chengdu, China: Sichuan basin, persistent overcast"),
    ("ZWWW", "isd", "51463599999", None, None, "Urumqi, China: Central Asian desert basin"),
    ("ZYHB", "isd", "54161199999", None, None, "Harbin, China: cold continental winter"),
    ("RKSI", "isd", "47113199999", None, None, "Incheon, South Korea: Yellow Sea coast, monsoon"),
    ("RJCC", "isd", "47425099999", None, None, "Sapporo, Japan: sea-effect snow"),
    ("RJSN", "isd", "47573043318", None, None, "Niigata, Japan: Sea of Japan coast snow"),
    ("RJSS", "isd", "47569099999", None, None, "Sendai, Japan: Pacific lee of winter monsoon"),
    ("UHWW", "isd", "31974199999", None, None, "Vladivostok, Russia: Pacific coast, dry winter monsoon"),
    ("UNNT", "isd", "29634099999", None, None, "Novosibirsk, Russia: Siberian continental"),
    ("ZMUB", "isd", "44292099999", None, None, "Ulaanbaatar, Mongolia: high cold steppe"),
    ("UAAA", "isd", "36872099999", None, None, "Almaty, Kazakhstan: Tian Shan foothills"),
    ("OIII", "isd", "40754099999", None, None, "Tehran, Iran: Alborz foothills, semi-arid"),
    ("VABB", "isd", "43003099999", None, None, "Mumbai, India: monsoon coast"),
    ("VECC", "isd", "42809099999", None, None, "Kolkata, India: Bay of Bengal monsoon, cyclones"),
    ("VVNB", "isd", "48820099999", None, None, "Hanoi, Vietnam: monsoon, winter drizzle"),
    ("LLBG", "isd", "40180099999", None, None, "Tel Aviv, Israel: eastern Mediterranean"),
    ("OMDB", "isd", "41194099999", None, None, "Dubai, UAE: hot desert coast"),
    ("LTBA", "isd", "17060099999", None, None, "Istanbul, Turkey: Black Sea and Marmara"),
    ("LTAC", "isd", "17128099999", None, None, "Ankara, Turkey: Anatolian plateau"),
    ("EDDH", "isd", "10147099999", None, None, "Hamburg, Germany: North Sea lowland"),
    ("EDDB", "isd", "10385099999", None, None, "Berlin, Germany: central European plain"),
    ("EPWA", "isd", "12375099999", None, None, "Warsaw, Poland: continental Europe"),
    ("ENBR", "isd", "01311099999", None, None, "Bergen, Norway: windward Atlantic coast"),
    ("ENGM", "isd", "01384099999", None, None, "Oslo, Norway: lee of Scandinavian mountains"),
    ("EFHK", "isd", "02974099999", None, None, "Helsinki, Finland: Baltic coast"),
    ("LIMC", "isd", "16066099999", None, None, "Milan, Italy: Po Valley fog, lee of the Alps"),
    ("LIRF", "isd", "16242099999", None, None, "Rome, Italy: Tyrrhenian coast"),
    ("LFPG", "isd", "07157099999", None, None, "Paris, France: Atlantic fronts inland"),
    ("EIDW", "isd", "03969099999", None, None, "Dublin, Ireland: Atlantic maritime"),
    ("LKPR", "isd", "11518099999", None, None, "Prague, Czechia: central European basin"),
    ("LROP", "isd", "15421099999", None, None, "Bucharest, Romania: continental lowland"),
    ("HTDA", "isd", "63894099999", None, None, "Dar es Salaam, Tanzania: Indian Ocean tropics"),
    ("FYWH", "isd", "68112099999", None, None, "Windhoek, Namibia: semi-arid plateau"),
    ("DAAG", "isd", "60390099999", None, None, "Algiers, Algeria: southern Mediterranean"),
    ("GMMN", "isd", "60156099999", None, None, "Casablanca, Morocco: Atlantic subtropics"),
    ("FZAA", "isd", "64210099999", None, None, "Kinshasa, DR Congo: equatorial Africa"),
    ("DGAA", "isd", "65472099999", None, None, "Accra, Ghana: Gulf of Guinea coast"),
    ("SBBR", "isd", "83378099999", None, None, "Brasilia, Brazil: tropical savanna plateau"),
    ("SBRF", "isd", "82899099999", None, None, "Recife, Brazil: Atlantic trade wind coast"),
    ("SPJC", "isd", "84628099999", None, None, "Lima, Peru: cold current desert coast, fog"),
    ("SVMI", "isd", "80415099999", None, None, "Caracas, Venezuela: Caribbean coast"),
    ("SCFA", "isd", "85442099999", None, None, "Antofagasta, Chile: Atacama coast"),
    ("YBAS", "isd", "94326099999", None, None, "Alice Springs, Australia: arid interior"),
    ("YSCB", "isd", "94926099999", None, None, "Canberra, Australia: tablelands"),
    ("NZWN", "isd", "93436000488", None, None, "Wellington, New Zealand: windy strait"),
    ("CYFB", "isd", "71909099999", None, None, "Iqaluit, Canada: Arctic coast"),
    ("CYQT", "isd", "71749099999", None, None, "Thunder Bay, Canada: Lake Superior north shore"),
    ("CYQB", "isd", "71708099999", None, None, "Quebec City, Canada: St. Lawrence valley"),
    ("CYEG", "isd", "71123099999", None, None, "Edmonton, Canada: northern prairie"),
    ("BGBW", "isd", "04270099999", None, None, "Narsarsuaq, Greenland: fjord, ice sheet winds"),
    ("UEEE", "isd", "21823099999", None, None, "Yakutsk, Russia: extreme continental cold"),
    ("EKO", "asos", "EKO", YEAR_START, YEAR_END, "Elko, NV: Great Basin cold semi-arid"),
    ("ZWSH", "isd", "51709099999", None, None, "Kashgar, China: Tarim Basin cold desert"),
    ("ZMDZ", "isd", "44373099999", None, None, "Dalanzadgad, Mongolia: Gobi cold desert"),
    ("UTAA", "isd", "38880099999", None, None, "Ashgabat, Turkmenistan: Karakum desert edge"),
    ("UACC", "isd", "35188099999", None, None, "Astana, Kazakhstan: cold steppe"),
    ("SAVC", "isd", "87860099999", None, None, "Comodoro Rivadavia, Argentina: Patagonian steppe winds"),
    ("SAVT", "isd", "87828099999", None, None, "Trelew, Argentina: Patagonian cold desert"),
    ("DRRN", "isd", "61052099999", None, None, "Niamey, Niger: Sahel monsoon squall lines"),
    ("GABS", "isd", "61291099999", None, None, "Bamako, Mali: Sahel savanna"),
    ("FTTJ", "isd", "64700099999", None, None, "N'Djamena, Chad: Sahel, Harmattan dust"),
    ("ZULS", "isd", "55591099999", None, None, "Lhasa, China: Tibetan Plateau"),
    ("SOCA", "isd", "81405099999", None, None, "Cayenne, French Guiana: tropical monsoon coast"),
    ("GFLL", "isd", "61856099999", None, None, "Freetown, Sierra Leone: West African monsoon coast"),
    ("VOCC", "isd", "43353099999", None, None, "Kochi, India: Kerala monsoon onset"),
    ("ENSB", "isd", "01008099999", None, None, "Longyearbyen, Svalbard: high Arctic"),
    ("CYRB", "isd", "71924099999", None, None, "Resolute, Canada: Arctic archipelago"),
    ("EGYP", "isd", "88889099999", None, None, "Mount Pleasant, Falkland Islands: Southern Ocean westerlies"),
    ("VRK", "isd", "24266099999", None, None, "Verkhoyansk, Russia: extreme continental Siberia"),
]

GLOBAL_SERIES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "global_stations.csv")
if os.path.exists(GLOBAL_SERIES_PATH):
    with open(GLOBAL_SERIES_PATH, newline="") as f:
        SERIES += [(row["id"], row["source"], row["station"], None, None, row["description"]) for row in csv.DictReader(f)]

COLUMNS = ["time", "pressure_hpa", "temperature_c", "humidity_percent", "precipitation_mm",
           "weather", "gust_kt", "wind_kt", "sky_cover", "cloud_types"]
MAX_PRESSURE_JUMP_HPA = 10.0
METERS_PER_SECOND_TO_KNOTS = 1.94384
SKY_ORDER = ["CLR", "SKC", "NSC", "FEW", "SCT", "BKN", "OVC", "VV"]

def download_asos(station, start, end):
    y1, m1, d1 = start.split("-")
    y2, m2, d2 = end.split("-")
    params = [("station", station), ("year1", y1), ("month1", m1), ("day1", d1),
              ("year2", y2), ("month2", m2), ("day2", d2), ("tz", "Etc/UTC"),
              ("format", "onlycomma"), ("latlon", "yes"), ("elev", "yes"), ("missing", "M"), ("trace", "T"),
              ("report_type", "3"), ("report_type", "4")]
    params += [("data", d) for d in ("tmpc", "relh", "mslp", "p01m", "wxcodes", "gust", "sknt",
                                     "skyc1", "skyc2", "skyc3", "skyc4", "metar")]
    url = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=600) as response:
        rows = list(csv.DictReader(io.StringIO(response.read().decode())))
    clean = lambda v: "" if v in ("M", "T") else v
    observations = []
    for row in rows:
        layers = [row[k] for k in ("skyc1", "skyc2", "skyc3", "skyc4") if row[k] in SKY_ORDER]
        observations.append({
            "time": row["valid"].replace(" ", "T") + ":00Z",
            "pressure": clean(row["mslp"]),
            "temperature": clean(row["tmpc"]),
            "humidity": clean(row["relh"]),
            "precipitation": clean(row["p01m"]),
            "weather": clean(row["wxcodes"]),
            "gust": clean(row["gust"]),
            "wind": clean(row["sknt"]),
            "sky": max(layers, key=SKY_ORDER.index) if layers else "",
            "clouds": " ".join(metar_cloud_types(row["metar"])) if row["metar"] != "M" else "",
        })
    return observations, (rows[0]["lat"], rows[0]["lon"], rows[0]["elevation"])


def isd_value(field, index, scale, missing):
    parts = field.split(",") if field else []
    if len(parts) <= index or parts[index].lstrip("+-") == missing:
        return None
    try:
        return int(parts[index]) / scale
    except ValueError:
        return None


# WHY: ISD stores WMO present weather codes; the benchmark reads METAR style codes
def isd_weather(row):
    codes = []
    manual = isd_value(row.get("MW1", ""), 0, 1, "99")
    if manual is not None:
        ww = int(manual)
        if ww == 17 or 91 <= ww <= 99:
            codes.append("TS")
        if 50 <= ww <= 59:
            codes.append("DZ")
        elif 60 <= ww <= 69 or 80 <= ww <= 84 or 91 <= ww <= 92:
            codes.append("RA")
        elif 70 <= ww <= 79 or 85 <= ww <= 88 or 93 <= ww <= 94:
            codes.append("SN")
    automated = isd_value(row.get("AW1", ""), 0, 1, "99")
    if automated is not None:
        ww = int(automated)
        if 90 <= ww <= 96:
            codes.append("TS")
        if 40 <= ww <= 49 or 60 <= ww <= 68 or 80 <= ww <= 84:
            codes.append("RA")
        elif 50 <= ww <= 58:
            codes.append("DZ")
        elif 70 <= ww <= 78 or 85 <= ww <= 87:
            codes.append("SN")
    return " ".join(dict.fromkeys(codes))


def isd_sky(row):
    oktas = isd_value(row.get("GF1", ""), 0, 1, "99")
    if oktas is None:
        layers = [isd_value(row.get(f"GA{i}", ""), 0, 1, "99") for i in range(1, 7)]
        layers = [layer for layer in layers if layer is not None]
        oktas = max(layers) if layers else None
    if oktas is None:
        return ""
    oktas = int(oktas)
    if oktas == 0:
        return "CLR"
    if oktas <= 2:
        return "FEW"
    if oktas <= 4:
        return "SCT"
    if oktas <= 7:
        return "BKN"
    return "OVC" if oktas == 8 else "VV"


METAR_WEATHER = re.compile(
    r"^(\+|-)?(MI|PR|BC|DR|BL|SH|TS|FZ){0,2}(DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PY|PO|SQ|FC|SS|DS){0,3}$"
)
METAR_SKY = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)")
METAR_LAYER_TYPE = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU)$")
# WHY: Canadian METAR remarks list each layer's cloud type and oktas, such as SC4AC2; towering cumulus and cumulus
# fractus are logged as cumulus in the app, and stratus fractus as stratus
CANADIAN_CLOUD_TYPES = {"CI": "Cirrus", "CC": "Cirrocumulus", "CS": "Cirrostratus", "AC": "Altocumulus",
                        "ACC": "Altocumulus", "AS": "Altostratus", "NS": "Nimbostratus", "SC": "Stratocumulus",
                        "ST": "Stratus", "SF": "Stratus", "CU": "Cumulus", "CF": "Cumulus", "TCU": "Cumulus",
                        "CB": "Cumulonimbus"}
CANADIAN_CLOUD_REMARK = re.compile(r"\b(TCU|ACC|CI|CC|CS|AC|AS|NS|SC|ST|SF|CU|CF|CB)(\d)")
ISD_CLOUD_TYPES = {"00": "Cirrus", "01": "Cirrocumulus", "02": "Cirrostratus", "03": "Altocumulus",
                   "04": "Altostratus", "05": "Nimbostratus", "06": "Stratocumulus", "07": "Stratus", "08": "Cumulus",
                   "09": "Cumulonimbus"}
METAR_GUST = re.compile(r"^(\d{3}|VRB|///)\d{2,3}G(\d{2,3})(KT|MPS)$")
METAR_END = ("RMK", "TEMPO", "BECMG", "NOSIG", "FCST")


def parse_metar(text):
    """Returns the weather codes, sky cover and gust (kt) from the observed part of a METAR"""
    # WHY: ISD prefixes the raw report with a remark id and length, such as MET078METAR
    report = re.search(r"(METAR|SPECI) (.*)", text)
    if report is None:
        return None
    weather, layers, gust = [], [], None
    for token in report.group(2).replace("=", " ").split()[1:]:
        if token in METAR_END:
            break
        if token in ("CAVOK", "NSC", "NCD", "SKC", "CLR"):
            layers.append("CLR" if token in ("CAVOK", "SKC", "CLR") else "NSC")
            continue
        sky = METAR_SKY.match(token)
        if sky:
            layers.append(sky.group(1))
            continue
        wind = METAR_GUST.match(token)
        if wind:
            gust = int(wind.group(2)) * (METERS_PER_SECOND_TO_KNOTS if wind.group(3) == "MPS" else 1)
            continue
        if any(c.isdigit() for c in token) or "/" in token or len(token) < 2:
            continue
        if METAR_WEATHER.match(token) and token not in ("+", "-"):
            weather.append(token)
    return {
        "weather": " ".join(weather),
        "sky": max(layers, key=SKY_ORDER.index) if layers else "",
        "gust": "" if gust is None else round(gust, 1),
    }


def metar_cloud_types(text):
    """The cloud types in a METAR: cumulonimbus from its cloud layers, and every type from Canadian remarks"""
    report = re.search(r"(METAR|SPECI) (.*)", text)
    body = report.group(2) if report else text
    observed, _, remarks = body.partition(" RMK ")
    types = {"Cumulonimbus" for token in observed.split()
             if (layer := METAR_LAYER_TYPE.match(token)) and layer.group(3) == "CB"}
    types |= {CANADIAN_CLOUD_TYPES[code] for code, _ in CANADIAN_CLOUD_REMARK.findall(remarks)}
    return sorted(types)


def isd_cloud_types(row):
    layers = (row.get(f"GA{i}", "").split(",") for i in range(1, 7))
    return {ISD_CLOUD_TYPES[layer[4]] for layer in layers if len(layer) > 4 and layer[4] in ISD_CLOUD_TYPES}


def isd_pressure(row, use_sea_level_pressure):
    if use_sea_level_pressure:
        return isd_value(row.get("SLP", ""), 0, 10, "99999")
    return isd_value(row.get("MA1", ""), 0, 10, "99999")


def download_isd(station):
    url = f"https://noaa-global-hourly-pds.s3.amazonaws.com/{ISD_YEAR}/{station}.csv"
    with urllib.request.urlopen(url, timeout=600) as response:
        rows = list(csv.DictReader(io.StringIO(response.read().decode())))
    hours = lambda field, missing: len({row["DATE"][:13] for row in rows if isd_value(row.get(field, ""), 0, 10, missing) is not None})
    # WHY: METAR-only stations leave SLP missing and report the altimeter setting (QNH, usually whole hPa) instead
    use_sea_level_pressure = hours("SLP", "99999") >= 0.8 * hours("MA1", "99999")
    by_time = {}
    for row in rows:
        by_time.setdefault(row["DATE"], []).append(row)
    observations = []
    pressure_hours = set()
    for date in sorted(by_time):
        group = by_time[date]
        hour = date[:13]
        pressure = next((p for p in (isd_pressure(row, use_sea_level_pressure) for row in group) if p is not None), None)
        # WHY: Some ISD stations report every 10 minutes; the app records about every 30 minutes
        if pressure is not None and hour in pressure_hours:
            pressure = None
        if pressure is not None:
            pressure_hours.add(hour)
        first = lambda f: next((v for v in (f(row) for row in group) if v not in (None, "")), None)
        temperature = first(lambda row: isd_value(row.get("TMP", ""), 0, 10, "9999"))
        dew = first(lambda row: isd_value(row.get("DEW", ""), 0, 10, "9999"))
        humidity = ""
        if temperature is not None and dew is not None:
            humidity = round(100 * pow(10, 7.5 * dew / (237.3 + dew) - 7.5 * temperature / (237.3 + temperature)), 1)
        precipitation = first(lambda row: isd_value(row.get("AA1", ""), 1, 10, "9999")
                              if (isd_value(row.get("AA1", ""), 0, 1, "99") or 99) <= 1 else None)
        metar = first(lambda row: parse_metar(row.get("REM", "")))
        if metar is not None:
            weather, sky = metar["weather"], metar["sky"]
            gust = metar["gust"]
        else:
            weather = " ".join(dict.fromkeys(" ".join(isd_weather(row) for row in group).split()))
            sky = first(isd_sky) or ""
            gust = first(lambda row: isd_value(row.get("OC1", ""), 0, 10, "9999"))
            gust = "" if gust is None else round(gust * METERS_PER_SECOND_TO_KNOTS, 1)
        wind = first(lambda row: isd_value(row.get("WND", ""), 3, 10, "9999"))
        clouds = set()
        for row in group:
            clouds |= isd_cloud_types(row) | set(metar_cloud_types(row.get("REM", "")))
        observations.append({
            "time": date + "Z",
            "pressure": "" if pressure is None else f"{pressure:.1f}",
            "temperature": "" if temperature is None else temperature,
            "humidity": humidity,
            "precipitation": "" if precipitation is None else precipitation,
            "weather": weather,
            "gust": gust,
            "wind": "" if wind is None else round(wind * METERS_PER_SECOND_TO_KNOTS, 1),
            "sky": sky,
            "clouds": " ".join(sorted(clouds)),
        })
    first_row = rows[0]
    source = "SLP" if use_sea_level_pressure else "QNH"
    print(f"{station}: pressure from {source}")
    return observations, (first_row["LATITUDE"], first_row["LONGITUDE"], first_row["ELEVATION"])


def is_plausible_pressure(observations, i):
    # WHY: Some stations occasionally report sea level pressure tens of hPa off, which a phone barometer would not
    pressure = float(observations[i]["pressure"])
    if not 900 <= pressure <= 1080:
        return False
    neighbours = sorted(float(o["pressure"]) for o in observations[max(0, i - 6):i + 7]
                        if o is not observations[i] and o["pressure"] != "")
    if not neighbours:
        return True
    return abs(pressure - neighbours[len(neighbours) // 2]) <= MAX_PRESSURE_JUMP_HPA


def save_series(directory, series_id, observations):
    removed = 0
    with gzip.open(os.path.join(directory, f"{series_id}.csv.gz"), "wt", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for i, observation in enumerate(observations):
            pressure = observation["pressure"]
            if pressure != "" and not is_plausible_pressure(observations, i):
                pressure = ""
                removed += 1
            writer.writerow([observation["time"], pressure, observation["temperature"], observation["humidity"],
                             observation["precipitation"], observation["weather"], observation["gust"],
                             observation["wind"], observation["sky"], observation["clouds"]])
    return removed


def download(selected_ids=()):
    """
    Downloads every series, replacing the stations already saved, or only the series with the given ids (keeping the
    rest of the data).
    """
    selected_ids = set(selected_ids)
    unknown = selected_ids - {series[0] for series in SERIES}
    if unknown:
        raise SystemExit(f"Unknown series: {', '.join(sorted(unknown))}")
    selected = [series for series in SERIES if not selected_ids or series[0] in selected_ids]

    os.makedirs(STATIONS, exist_ok=True)
    stations_path = os.path.join(STATIONS, "stations.csv")
    index = {}
    if selected_ids and os.path.exists(stations_path):
        with open(stations_path) as f:
            index = {row[0]: row for row in list(csv.reader(f))[1:]}
    else:
        for name in os.listdir(STATIONS):
            if name.endswith(".csv.gz"):
                os.remove(os.path.join(STATIONS, name))

    for series_id, source, station, start, end, description in selected:
        if source == "asos":
            observations, (latitude, longitude, elevation) = download_asos(station, start, end)
            # WHY: The Mesonet rejects rapid repeated requests
            time.sleep(5)
        else:
            observations, (latitude, longitude, elevation) = download_isd(station)
        if not observations:
            raise RuntimeError(f"No observations for {series_id}")
        removed = save_series(STATIONS, series_id, observations)
        index[series_id] = [series_id, latitude, longitude, elevation, description]
        print(f"{series_id}: {len(observations)} observations, {removed} implausible pressures removed")

    with open(stations_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "latitude", "longitude", "elevation_m", "description"])
        writer.writerows(index[series[0]] for series in SERIES if series[0] in index)


def download_missing():
    if not os.path.exists(os.path.join(STATIONS, "stations.csv")):
        download()
        return
    missing = [series[0] for series in SERIES if not os.path.exists(os.path.join(STATIONS, f"{series[0]}.csv.gz"))]
    if missing:
        download(missing)


def load_stations():
    with open(os.path.join(STATIONS, "stations.csv")) as f:
        return [dict(row, latitude=float(row["latitude"]), longitude=float(row["longitude"]),
                     elevation_m=float(row["elevation_m"])) for row in csv.DictReader(f)]


def load_observations(station_id):
    """The observations of a station as rows of text, in time order"""
    path = os.path.join(STATIONS, f"{station_id}.csv.gz")
    if not os.path.exists(path):
        raise FileNotFoundError(f"{path} is missing, run generate-weather-model.py")
    with gzip.open(path, "rt") as f:
        return sorted(csv.DictReader(f), key=lambda row: row["time"])


PRECIPITATION_CODES = ("RA", "SN", "DZ", "PL", "GR", "GS", "UP", "SG", "IC")
FROZEN_CODES = ("SN", "SG", "PL", "IC")
CLEAR_SKY_COVERS = ("CLR", "SKC", "NSC")
MEASURABLE_PRECIPITATION_MM = 0.25
HEAVY_PRECIPITATION_MM = 6
STORM_GUST_KNOTS = 35
WINDY_GUST_KNOTS = 25
WINDY_SUSTAINED_KNOTS = 20


def number(value):
    return float(value) if value else 0.0


class Weather:
    """What an observation reports, from its text columns. clear and overcast are None when it reports no sky."""

    def __init__(self, observation):
        codes = [c for c in observation["weather"].split() if not c.startswith("VC")]
        precipitation, gust = number(observation["precipitation_mm"]), number(observation["gust_kt"])
        self.thunder = any("TS" in c for c in codes)
        self.wet = precipitation >= MEASURABLE_PRECIPITATION_MM or any(w in c for c in codes for w in PRECIPITATION_CODES)
        self.snow = any(f in c for c in codes for f in FROZEN_CODES)
        self.storm = self.thunder or gust >= STORM_GUST_KNOTS or precipitation >= HEAVY_PRECIPITATION_MM
        self.windy = gust >= WINDY_GUST_KNOTS or number(observation["wind_kt"]) >= WINDY_SUSTAINED_KNOTS
        cover = observation["sky_cover"]
        self.clear = cover in CLEAR_SKY_COVERS + ("FEW",) if cover else None
        self.overcast = cover in ("BKN", "OVC", "VV") if cover else None
