import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STATIONS = os.path.join(ROOT, "source", "weather")
OUTPUT = os.path.join(ROOT, "output", "weather")
TRAIL_SENSE_ASSETS = os.environ.get(
    "TRAIL_SENSE_ASSETS", os.path.join(ROOT, "..", "Trail-Sense", "app", "src", "main", "assets")
)


def model_path(*parts):
    """
    The path of a model file this repo generates (in output/), or the copy shipped in the Trail Sense app when it hasn't
    been generated here.
    """
    for directory in (os.path.join(ROOT, "output"), TRAIL_SENSE_ASSETS):
        path = os.path.join(directory, *parts)
        if os.path.exists(path):
            return path
    raise FileNotFoundError(f"{os.path.join(*parts)} is in neither output/ nor {TRAIL_SENSE_ASSETS}")
