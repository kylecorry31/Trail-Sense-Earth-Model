import os
import pickle
import sys

from scripts.weather import calibration, check, export, fit, stations
from scripts.weather.network import Options

# INPUT
# The hours between the samples of a station; fewer hours give more samples, which take longer and more memory to fit
sample_hours = 6
hidden_layers = (32, 32)
epochs = 120
l2_penalty = 3e-4

######## Program, don't modify ########
cache_directory = "output/weather-cache"
stations.download_missing()

options = Options(hidden_layers=hidden_layers, epochs=epochs, sample_hours=sample_hours, l2_penalty=l2_penalty,
                  lr_decay=True)
model, held = fit.fit(options)
model["calibration"] = calibration.calibrate(held)
print(f"\nnetworks and calibration maps: {calibration.size_kb(model):.0f} KB as floats")

os.makedirs(cache_directory, exist_ok=True)
with open(f"{cache_directory}/model.pkl", "wb") as file:
    pickle.dump(model, file)
with open(f"{cache_directory}/held_out.pkl", "wb") as file:
    pickle.dump(held, file)

if not check.check(model, options):
    sys.exit("The model failed the forecaster checks, so it was not exported")
export.export(model, held, "output/weather")
