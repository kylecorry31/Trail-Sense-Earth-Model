"""
Scores a weather forecast network (WeatherNetworkCoefficients.kt) the way Trail Sense's WeatherForecastBenchmarkTest
does: the forecast of every hour of every station against what the station reported, written to
output/weather/benchmark (results.csv, report.md and, with --short-history, short-history.md).

python benchmark-weather-model.py [--coefficients FILE] [--stations ID,ID] [--processes N] [--short-history]

By default the network is the one generate-weather-model.py wrote, or the one in the Trail Sense repo when there is none.
"""
import argparse
import os
from multiprocessing import Pool

from scripts import weather_benchmark as benchmark, weather_network, weather_stations
from scripts.weather_paths import OUTPUT, ROOT

TRAIL_SENSE_COEFFICIENTS = os.path.join(
    ROOT, "..", "Trail-Sense", "app", "src", "main", "java", "com", "kylecorry", "trail_sense", "tools", "weather",
    "domain", "forecasting", "model", "WeatherNetworkCoefficients.kt")

parser = argparse.ArgumentParser()
parser.add_argument("--coefficients")
parser.add_argument("--stations", help="comma separated station ids, by default all")
parser.add_argument("--processes", type=int, default=os.cpu_count())
parser.add_argument("--short-history", action="store_true")
arguments = parser.parse_args()

coefficients = arguments.coefficients or next(
    path for path in (os.path.join(OUTPUT, "WeatherNetworkCoefficients.kt"), TRAIL_SENSE_COEFFICIENTS) if os.path.exists(path))
print(f"Network: {coefficients}")
network = weather_network.read_kotlin(coefficients)
selected = set(filter(None, (arguments.stations or "").split(",")))
infos = [s for s in weather_stations.load_stations() if not selected or s["id"] in selected]
output = os.path.join(OUTPUT, "benchmark")
os.makedirs(output, exist_ok=True)

with Pool(arguments.processes) as pool:
    scores = pool.map(benchmark.score_series, [(info, network, benchmark.HISTORY_HOURS, 0.0) for info in infos])
    station_results = benchmark.results(scores)
    stations = [benchmark.Station(info, weather_stations.load_observations(info["id"])) for info in infos]
    with open(os.path.join(output, "results.csv"), "w") as f:
        f.write(benchmark.to_csv(station_results))
    with open(os.path.join(output, "report.md"), "w") as f:
        f.write(benchmark.to_report(stations, station_results))
    print(f"Wrote {output}/results.csv and report.md")

    if arguments.short_history:
        rows = []
        for label, hours, missing in benchmark.SHORT_HISTORY_SCENARIOS:
            scenario = pool.map(benchmark.score_series, [(info, network, hours, missing) for info in infos])
            rows.append((label, benchmark.results(scenario)[benchmark.ALL]))
        with open(os.path.join(output, "short-history.md"), "w") as f:
            f.write(benchmark.to_short_history(rows))
        print(f"Wrote {output}/short-history.md")

for metric, value in station_results[benchmark.ALL].items():
    print(f"{metric}: {value:.4f}")
