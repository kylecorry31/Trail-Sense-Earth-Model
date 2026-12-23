# Trail-Sense-Earth-Model
A generator for Trail Sense which generates Earth models such as historic temperatures and geoids.

## Models

### Temperature
Generated with generate-temperature-model.py.

The temperature model is generated using the MERRA-2 reanalysis data (the 1991 - 2020 climate normal). It is generated using the following steps, separately for the monthly highs (T2MMAX) and lows (T2MMIN):
1. Download the T2MMIN and T2MMAX variables from the MERRA-2 reanalysis data.
2. Calculate the monthly climate averages of each variable, converted to sea level using the ETOPO DEM.
3. Perform harmonic analysis on the 12 monthly averages to get the annual cycle of every cell: the mean, plus the cosine and sine of each of the first 4 harmonics.
4. Fit a polynomial of the sine of latitude (degree 4, weighted by the area of each row) to the mean image and subtract it, which narrows the range of the mean. The coefficients of the polynomial are stored in the app.
5. Stretch each image to 8 bits using a linear stretch (value = pixel / a - b), with the coefficients stored in the app.
6. Save each image as a lossy WEBP. Each image is encoded at a range of qualities, and the quality of each is chosen to get the lowest area-weighted error within the size budget. The mean counts twice as much as each harmonic image in the error, since it applies to every month. In practice, this leads to the lower harmonics being encoded at lower quality since they contribute less to the overall error.

To get the temperature in a month, the app reads the 9 values at the location, reverses the stretch, adds the latitude polynomial back to the mean, sums the harmonics for the month, and adjusts the sea level temperature to the elevation at the location.

The test data for the model can be generated with generate-temperature-test-data.py.

### Wind
Generated with generate-wind-model.py.

The wind model is the mean 10 m wind of each month, generated using the MERRA-2 reanalysis data (the 1991 - 2020 climate normal). It is generated using the following steps, separately for the eastward (U10M) and northward (V10M) wind:
1. Download the U10M and V10M variables from the MERRA-2 monthly means.
2. Calculate the climate average of each month.
3. Save the annual cycle of every cell the same way as the temperature model (steps 3 to 6), with both quantities sharing the size budget.

To get the wind in a month, the app reads the 5 values at the location (the mean and 2 harmonics), reverses the stretch, adds the latitude polynomial back to the mean, and sums the harmonics for the month.

The test data for the model can be generated with generate-wind-test-data.py.

### Cloud
Generated with generate-cloud-model.py.

The cloud model is the mean fraction of the sky covered by cloud (0 to 1) in each month, generated using the MERRA-2 reanalysis data (the 1991 - 2020 climate normal). It is generated using the following steps:
1. Download the CLDTOT variable from the MERRA-2 monthly mean radiation diagnostics.
2. Calculate the climate average of each month.
3. Save the annual cycle of every cell the same way as the temperature model (steps 3 to 6).

The app reads it the same way as the temperature model.

The test data for the model can be generated with generate-cloud-test-data.py.

### Precipitation
Generated with generate-precipitation-model.py.

The precipitation model is generated using the ERA5 monthly averaged reanalysis data (the 1991 - 2020 climate normal). It is generated using the following steps:
1. Download the total precipitation variable from ERA5 for every year of the normal.
2. Calculate the climate average of each month and convert it to the monthly total in mm.
3. Average the source pixels down to the model resolution.
4. Take the square root of each monthly total. This keeps the error proportional to the amount of precipitation, so dry places keep their detail and wet places don't waste bits.
5. Stretch the square root linearly to 8 bits.
6. Save each month as a lossy WEBP.

To get the precipitation in a month, the app reads the pixel of that month at the location and reverses the stretch (mm = (pixel / a - b)^2).

The test data for the model can be generated with generate-precipitation-test-data.py.

### Tides
Generated with generate-tide-model.py.

The tide model is a list of points, each with the amplitude and phase of 17 tidal constituents, saved as tide-model.tsgeo (a [geo point file](docs/geo-point-file-format.md) of type `tide_model`). The points are tide gauges, and between them (where the closest gauge is far away) points from the EOT20 ocean tide model. It is generated using the following steps:
1. Download the NOAA harmonic constituents, TICON-4, EOT20, and the Natural Earth land data.
2. Load the gauges: the NOAA harmonic stations and the TICON-4 coastal gauges without any quality issues and with at least 10 cm of M2 plus K1 tide. TICON-4 gauges found to be wrong against official predictions are skipped, as are TICON-4 gauges whose M2 tide is more than 15 minutes off from the tide of the 2 to 6 gauges within 5 km that agree with each other within 5 minutes (NOAA's stations are never skipped, but count as neighbors). Modern gauges are preferred: the NOAA stations, then TICON-4 gauges whose record ended in 2000 or later and that are not digitized paper records (GESLA's data archaeology), and last the historical gauges, which are dropped if a modern gauge is within 5 km. Where gauges are within 1 km of each other, the first of these is used (and of equals, the one with the longest record).
3. Load the TICON-4 river gauges without any quality issues (of any tide size, since a river gauge with almost no tide shows the river is not tidal there) that are more than 1 km from a coastal gauge and within 100 km of one. They are flagged with a `river` field.
4. Drop the coastal gauges that are not needed (never NOAA's stations): a gauge is dropped if the other gauges predict the times of its tides to within 0.1 hours on average (as the app interpolates them) and another gauge is within 50 km. The most predictable gauges are dropped first, and not next to each other in the same round.
5. Load the amplitude and phase of each EOT20 constituent as a phasor (x, y). EOT20's SA phase is relative to the solar perigee, so the perigee's longitude (282.9 degrees) is added to it to match the gauges and the app. Land is masked using Natural Earth and only the ocean within 2 pixels (0.25 degrees) of land is kept. EOT20 has impossible tides (up to 46 m) at some points in rivers and estuaries, which are found by their S1 or T2 amplitude being over 20 cm. At these points every constituent except M2, M4, N2, and O1 is taken from the closest point without the problem.
6. Keep the EOT20 points that are more than 50 km from a coastal gauge, merging those within 5 km of each other. These points do not have the shallow water constituents (MS4, MN4, M6, MK3), so they are 0.
7. Rank the EOT20 points by how much the other points can't predict them (the same way they are interpolated by the app) and, after all of the gauges, save as many as keep the file within 215 KB (about 5,400).
8. Convert each point's constituents to an amplitude and phase. Minor constituents (N2, K2, J1, Q1) are stored as the ratio of their amplitude to a reference constituent and the difference of their phases. The square roots of the amplitudes are normalized to 0 to 1 by the max of each constituent (the maximums are in TideModel.kt), and the amplitudes and phases are stretched to 8 bits (6 bits for the long period constituents).

To get the tide at a location, the app reads the 4 closest points within 200 km and averages their phasors (reversing the normalization and the ratios), weighted by 1 / distance^3 (so a gauge at the location dominates). River gauges are only used within 25 km of the location, since the tide changes quickly along a river and a river gauge says little about the nearby coast. It derives P1, T2, 2N2, MU2, NU2, and L2 from the larger constituents, since EOT20 is unreliable for these near coasts (S1 is left out for the same reason). Then it sums the constituents at the time of interest. In places held out from the gauges, the model's tide times were within 30 minutes about 69% of the time (the previous model of EOT20 cells corrected by the gauges: 70%), and a median of 12.5 minutes off.

The generate-tide-prediction-constants.py script fetches the lunitidal interval and harmonic constituents of a NOAA station, for testing the model.

### Elevation
Generated with generate-dem.py.

The elevation model is generated using ETOPO 2022. It is generated using the following steps:
1. Download the ETOPO 2022 tiles (15 x 15 degrees) and the source identifier tiles. On many whole degree lines, ETOPO's last line of a degree is a copy of the first line of the next, so each copied pixel is replaced by a cubic estimate from the two lines on either side.
2. Remove the ocean and bathymetry by masking the pixels that the source identifier image does not mark as land or lake. Inland water is masked separately, so it can be kept apart from the ocean.
3. Skip tiles which are all ocean.
4. Resize each tile (averaging the source pixels) and save it according to the size:
   - **High**: 16-bit lossless (split across two channels) with a water mask channel (ocean, inland water, or land).
   - **Medium**: stretched to 8 bits, at the source resolution.
   - **Low** and **Mini**: stretched to 8 bits, lossy. The resolution and WebP quality of each tile is chosen to get the lowest error within a size budget. Every tile is saved at a range of resolutions and qualities, and the option for each tile that has the lowest total cost, while fitting in the budget, is chosen. The cost of an option is its mean absolute error plus its loss of detail (the elevation changes between nearby points that make up the gain of a route), weighted by the ground area of the tile, its relief, and its latitude.
5. **Mini** and **low** also save the summits the model flattens the most to peaks.tsgeo (see below), up to a size budget (256 KB for mini and 512 KB for low). A summit is the highest pixel within about 5 km that is at least 300 m above its surroundings. It is kept if the model is at least 110 m below it and already rises toward it by at least half that amount.
6. Write an index (index.json) with the stretch coefficients, bounds, and size of each tile, and zip the result.

To get the elevation at a location, the app reads the tile that contains it, interpolates the pixels around the location, and reverses the stretch. If the model has a peaks.tsgeo, the app also raises the model around nearby summits.

**peaks.tsgeo** is a [geo point file](docs/geo-point-file-format.md):

| Setting | Value |
| --- | --- |
| `cell_degrees` | 5 |
| `decimals` | 3 |
| `scale` field | 1 byte, step 1/64 |
| `base` field | 2 bytes, step 16 m |
| `properties` | `{"type": "peaks", "radius_meters": 4000}` |

The base is the average elevation of the model `radius_meters` (R) from the summit, and the scale makes the model reach the summit. At a distance d from a summit, where the model is at an elevation e, the app adds `scale * max(e - base, 0) * (1 - (d / R)^2)^2`, summed over the nearby summits. A point of a grid is raised by at least as much as the highest summit within the area it covers (with d measured from the nearest edge of that area), so summits keep their height on coarse grids.

The test data for the model can be generated with generate-dem-test-data.py.

### Stars
Generated with generate-star-model.py.

The star model is generated using the SIMBAD astronomical database and the IAU star names and constellation lines. It is generated using the following steps:
1. Query SIMBAD for all stars brighter than a magnitude cutoff, plus the stars needed for the constellation lines and a few additional stars.
2. Remove components of a star that has a parent object (ex. Alpha Crucis A when Alpha Crucis exists), and a few ignored stars.
3. Get the details of each star: Hipparcos ID, the IAU proper name (or the Bayer designation if it has none), coordinates, magnitude, proper motion, and color index.
4. Map the constellation lines to the Hipparcos IDs of the stars.
5. Output the stars and constellations as Kotlin code (output/stars.kt and output/constellations.kt).

To get the position of a star, the app applies the proper motion to the coordinates and converts them to the horizon at the location and time.

### Timezones
Generated with generate-timezone-location-map.py.

The timezone model is a coordinate for each timezone ID, which the app uses to find the closest timezone to a location. It is generated using the following steps:
1. Get the boundary geometry of each timezone from timezonefinder.
2. Skip the timezones that are not in a region (ex. Etc/GMT+1).
3. Remove the parts of the boundary that are entirely south of 60°S (Antarctic territory), except for timezones in the Antarctica region.
4. Find the extent of the remaining boundary (accounting for boundaries that cross the antimeridian) and use its center as the coordinate of the timezone.
5. Output the timezone IDs and coordinates (rounded to whole degrees) as a Kotlin array.

### Cell Towers
Generated with generate-cell-tower-model.py.

The cell tower model is a map of where cell service is likely to be available. It is generated using the following steps:
1. Download the FCC antenna registrations, OpenCelliD, and Mozilla Location Service (MLS) data.
2. Remove towers which are likely outdated or inaccurate: those not updated in the past 5 years, those with fewer than 3 samples (unless they are not changeable), those with a range over 20 km, and FCC towers that have been cancelled, terminated, or dismantled. Towers are deduplicated by network, country, and area, preferring the unchangeable entry and then the one with the most samples.
3. Merge the towers into a grid of 0.01 degrees (about 1 km): each square that has a tower is stored once, at its center, rounded to 2 decimal places (about 1 km).

**cell_towers.tsgeo** is a [geo point file](docs/geo-point-file-format.md):

| Setting | Value |
| --- | --- |
| `cell_degrees` | 5 |
| `decimals` | 2 |
| fields | none |
| `properties` | `{"type": "cell_towers"}` |

To check for service at a location, the app reads the towers near it from cell_towers.tsgeo and checks whether one is in range.

### Magnetic Field
Generated with generate-magnetic-field-model.py.

The magnetic field model is the World Magnetic Model (WMM) from NOAA. It is generated using the following steps:
1. Download the WMM coefficients file (WMM.COF).
2. Parse the Gauss coefficients (g and h) and their yearly rates of change (delta g and delta h) for each degree and order.
3. Output them as Java arrays.

To get the magnetic declination at a location, the app calculates the field from the spherical harmonic expansion of the coefficients, advanced to the date of interest using the yearly rates.

### Weather
Generated with generate-weather-model.py (needs PyTorch, and a GPU to finish in reasonable time).

The weather forecast model is five small neural networks (precipitation, wind, cloud, thunder and storm) that Trail Sense uses to forecast precipitation, storms, wind, thunderstorms, snow and the sky for the next 14 hours. They are trained and calibrated here, and the app only reads the exported asset files (one per network).

**Inputs** (the features of WeatherModel.kt): the sea level pressure with the daily pressure tide removed, its change over the past 1 to 48 hours (16 differences), how many hours of pressure history there are, the solar time of day and the time of year (as sines and cosines), the typical low and high temperature of the day (the climate at the elevation of the location), the log of the precipitation of the month, the mean 10 m wind of the day (east and north), the mean cloud cover of the day, and the clouds (or clear sky) the user logged in the past hour and 1 to 4 hours ago. Without a pressure history the pressure inputs are 0.

**Outputs** (scripts/weather/outputs.py) in the next 3 hours, 3 to 6 hours and 6 to 14 hours, as the NWS defines each condition: measurable precipitation (0.25 mm) and whether it is mostly snow, NWS windy (a sustained wind of 20 mph or a 35 knot gust), a mean sky cover of at least 1, 3 and 5 eighths (mostly clear, partly cloudy and cloudy), a thunderstorm, and a storm in the next 3 hours only (thunder, Wind Advisory wind, heavy or freezing precipitation). The cloud levels of a window share a softmax with a "none" case, and the rest are sigmoids. Each chance is calibrated with a piecewise linear map (by latitude band for wind and cloud, and a separate map when clouds are logged), and the export picks the threshold of every forecast for each sensitivity (and for the storm alert).

The network is trained on hourly airport observations (ASOS from the Iowa Environmental Mesonet and ISD from NOAA, 508 stations of a wide range of climates, 326 of them picked by `select-weather-stations.py`). Every few hours of every station is a sample: the pressure history before it is the input, and what the station reported after it is the label. Training also adds copies as a phone would record them (a short or patchy history, reading noise, a calibration offset and jumps in pressure) and copies with only a logged sky. The monthly normals of each station are read from the full precision climate normals the climate models save in images/ (MERRA-2 T2MMIN and T2MMAX brought to sea level with the ETOPO cell mean elevation, the ERA5 daily precipitation, the MERRA-2 10 m wind and the MERRA-2 cloud cover, so run `python generate-temperature-model.py`, `python generate-precipitation-model.py`, `python generate-wind-model.py` and `python generate-cloud-model.py` first, or `recalculate_normals = True` in the first to refresh them). They are sampled bilinearly (precipitation: the pixel the app reads), then the daily values interpolate between the month centers with a cubic, and the daily low and high cool at 6.5 C per km of elevation, as the app does. When images/ has no normals the app models (output/temperatures, output/precipitation, output/wind and output/cloud, or the copies in the Trail Sense app) are read the way the app reads them instead, which needs the stretch and trend coefficients in scripts/weather/climate.py updated when those models are regenerated.

It is generated using the following steps:
1. Download the hourly observations of the stations listed in scripts/weather/stations.py that are not in source/weather/ yet (one `<id>.csv.gz` per station, and stations.csv). The US stations use a rolling year ending at `YEAR_END`, so delete source/weather/ to refresh them.
2. Train each network on both fold types (5 folds of random stations, and 5 bands of 72 degrees of longitude, which hold out whole continents and show overfitting) for the held out chances, and on every station for the networks the app uses. The station samples are cached in output/weather-cache/.
3. Fit the calibration map of each chance on the held out chances: one map for every location, or one per latitude band for wind and the sky, and a map for when the user logged the sky. Each map has 16 knots (the app reads exactly 16): equal shares of the chances, except that the top share is split into smaller groups so rare high chances keep knots of their own. The scores of each choice are printed for both fold types.
4. Save the model and the held out chances to output/weather-cache/ (model.pkl and held_out.pkl).
5. Run the forecaster checks (scripts/weather/check.py), and stop without exporting unless the forecast responds to pressure the way a forecaster expects: a faster fall raises precipitation and storms, a rise lowers precipitation in 6 to 14 hours, a low pressure beats a high one, and cumulonimbus and nimbostratus raise thunderstorms and precipitation.
6. Pick the threshold of every forecast for each sensitivity (and for the storm alert), and write one file per network to output/weather/ (the format is in scripts/weather/export.py).

The app reads the network files from app/src/main/assets/weather/ when it makes a forecast, runs each network on the inputs, adds up the outputs of each chance and applies its calibration map.

The test data for the model can be generated with generate-weather-test-data.py (copy it to app/src/test/resources/weather/ in Trail Sense). `select-weather-stations.py` is a one-off tool that picks more ISD stations to fill gaps in the climates covered.

# Credits
## CRU
Climatic Research Unit (University of East Anglia) and Met Office (https://crudata.uea.ac.uk/cru/data/hrg/cru_ts_4.07/). Listed under the Open Government Licence: http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/

## MERRA-2
Global Modeling and Assimilation Office (GMAO) (2015), MERRA-2 statM_2d_slv_Nx: 2d,Monthly,Aggregated Statistics,Single-Level,Assimilation,Single-Level Diagnostics V5.12.4, Greenbelt, MD, USA, Goddard Earth Sciences Data and Information Services Center (GES DISC), Accessed: 2023-05-22, 10.5067/KVIMOMCUO83U

Global Modeling and Assimilation Office (GMAO) (2015), MERRA-2 tavgM_2d_slv_Nx: 2d,Monthly mean,Time-Averaged,Single-Level,Assimilation,Single-Level Diagnostics V5.12.4, Greenbelt, MD, USA, Goddard Earth Sciences Data and Information Services Center (GES DISC), Accessed: 2026-11-30, 10.5067/AP1B0BA5PD2K

Global Modeling and Assimilation Office (GMAO) (2015), MERRA-2 tavgM_2d_rad_Nx: 2d,Monthly mean,Time-Averaged,Single-Level,Assimilation,Radiation Diagnostics V5.12.4, Greenbelt, MD, USA, Goddard Earth Sciences Data and Information Services Center (GES DISC), Accessed: 2026-11-30, 10.5067/OU3HJDS973O0

## ETOPO 2022
NOAA National Centers for Environmental Information. 2022: ETOPO 2022 15 Arc-Second
Global Relief Model. NOAA National Centers for Environmental Information.
https://doi.org/10.25921/fd45-gt74 . Accessed 2023-05-26.
ETOPO 2022 metadata may be accessed here: ETOPO 2022 metadata landing page

## Natural Earth (for land masking)
Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.

## ERA5
Contains modified Copernicus Climate Change Service information 1991 - 2020. Neither the European Commission nor ECMWF is responsible for any use that may be made of the Copernicus information or data it contains.

Hersbach, H., Bell, B., Berrisford, P., Biavati, G., Horányi, A., Muñoz Sabater, J., Nicolas, J., Peubey, C., Radu, R., Rozum, I., Schepers, D., Simmons, A., Soci, C., Dee, D., Thépaut, J-N. (2023): ERA5 monthly averaged data on pressure levels from 1940 to present. Copernicus Climate Change Service (C3S) Climate Data Store (CDS), DOI: 10.24381/cds.6860a573 (Accessed on 17-NOV-2023)

## NOAA Integrated Surface Database
NOAA Integrated Surface Database (ISD) was accessed on 2026-11-29 from https://registry.opendata.aws/noaa-isd.

## Iowa Environmental Mesonet
ASOS weather observations from the Iowa Environmental Mesonet of Iowa State University (https://mesonet.agron.iastate.edu), accessed on 2026-11-29.

## Visible Earth
R. Stockli, E. Vermote, N. Saleous, R. Simmon and D. Herring (2005). The Blue
Marble Next Generation - A true color earth dataset including seasonal dynamics
from MODIS. Published by the NASA Earth Observatory. Corresponding author:
rstockli@climate.gsfc.nasa.gov

## ESA WorldCover
© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data
(2021) processed by ESA WorldCover consortium.

Zanaga, D., Van De Kerchove, R., Daems, D., et al. (2022). ESA WorldCover 10 m
2021 v200. https://doi.org/10.5281/zenodo.7254221

https://esa-worldcover.org/en/data-access

## Copernicus DEM (test data only)
Reference elevations for testing the DEM were generated using Copernicus DEM data via https://open-meteo.com.

ESA - Users, who, in their research, use the Copernicus DEM, are requested to use the following DOI when citing the data source in their publications: https://doi.org/10.5270/ESA-c5d3d65

## pyTMD
https://github.com/tsutterley/pyTMD

MIT License, Copyright (c) 2017 Tyler C Sutterley

## NOAA
NOAA CO-OPS API: https://api.tidesandcurrents.noaa.gov/mdapi/prod/ and https://api.tidesandcurrents.noaa.gov/api/prod/

WMM: https://www.ncei.noaa.gov/products/world-magnetic-model/wmm-coefficients

## EOT20
https://creativecommons.org/licenses/by/4.0/

Hart-Davis Michael, Piccioni Gaia, Dettmering Denise, Schwatke Christian, Passaro Marcello, Seitz Florian (2021). EOT20 - A global Empirical Ocean Tide model from multi-mission satellite altimetry. SEANOE. https://doi.org/10.17882/79489

## TICON-4
https://creativecommons.org/licenses/by/4.0/

Michael Hart-Davis, Denise Dettmering, Florian Seitz (2025). TICON-4: TIdal CONstants based on GESLA-4 sea-level records. SEANOE. https://doi.org/10.17882/109129

## SIMBAD
https://doi.org/10.1051/aas:2000332

This research has made use of the SIMBAD database, operated at CDS, Strasbourg, France. 2000,A&AS,143,9 , "The SIMBAD astronomical database", Wenger et al.

## timezonefinder
The MIT License (MIT)
Copyright (c) 2016 Evan Siroky

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## OpenCelliD
OpenCelliD Project is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License

https://opencellid.org/

## FCC
Public domain antenna registrations

https://www.fcc.gov/uls/transactions/daily-weekly

## Mozilla Location Service (MLS)
Public domain, final cell tower export. By Mozilla Corporation. Discontinued in 2024.

https://archive.org/details/MLS_Full_Cell_Export_Final
