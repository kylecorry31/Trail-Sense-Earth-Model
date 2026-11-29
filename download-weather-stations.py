import sys

from scripts import weather_stations

weather_stations.download(sys.argv[1:])
