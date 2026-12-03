"""
This script generates the data for testing the weather model, it is not intended to be used for creating one.

It outputs output/weather-tests/weather_model_golden.csv with a few inputs (with and without pressure and a logged sky,
at several latitudes) and every chance the app must compute from them, from the model generate-weather-model.py saved
in output/weather-cache (so it must be run first).
"""
import pickle

from scripts.weather import export

######## Program, don't modify ########
with open("output/weather-cache/model.pkl", "rb") as file:
    model = pickle.load(file)
with open("output/weather-cache/held_out.pkl", "rb") as file:
    held = pickle.load(file)
export.write_golden(model, held, "output/weather-tests/weather_model_golden.csv")
