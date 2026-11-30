import os
import threading
from concurrent.futures import ThreadPoolExecutor
from netCDF4 import Dataset
from scripts import to_tif
from scripts.progress import progress
import earthaccess

# Dew point / humidity might be retrieved from here: https://goldsmr4.gesdisc.eosdis.nasa.gov/opendap/hyrax/MERRA2_MONTHLY/M2TMNXSLV.5.12.4/2022/contents.html

temperature_offset = -273.15
source_folder = 'source/merra2'
credentials_file = 'nasa-credentials.txt'
# (concept ID, short name, file stream) of each collection
statistics_collection = ('C1276812828-GES_DISC', 'M2SMNXSLV', 'statM_2d_slv_Nx')
monthly_mean_collection = ('C1276812859-GES_DISC', 'M2TMNXSLV', 'tavgM_2d_slv_Nx')
monthly_radiation_collection = ('C1276812858-GES_DISC', 'M2TMNXRAD', 'tavgM_2d_rad_Nx')
WIND_NAMES = ['U10M', 'V10M']
CLOUD_NAME = 'CLDTOT'
# WHY: The netCDF and HDF5 libraries are not safe to use from several threads at once
netcdf_lock = threading.Lock()

def __get_version(year, month):
    revisions = [
        (2020, 9, 401),
        (2021, 6, 401),
        (2021, 7, 401),
        (2021, 8, 401),
        (2021, 9, 401),
    ]

    for revision in revisions:
        if year == revision[0] and month == revision[1]:
            return revision[2]

    if year <= 1991:
        return 100
    elif year < 2001:
        return 200
    elif year < 2011:
        return 300
    else:
        return 400

def __get_data(year, month, data_point, collection, offset):
    version = __get_version(year, month)
    concept_id, short_name, stream = collection
    dataset_url = f'https://opendap.earthdata.nasa.gov/collections/{concept_id}/granules/{short_name}.5.12.4:MERRA2_{version}.{stream}.{year}{str(month).zfill(2)}.nc4.dap.nc4?dap4.ce=/{data_point}'
    session = earthaccess.get_requests_https_session()
    response = session.get(dataset_url, timeout=600)
    session.close()
    response.raise_for_status()
    with netcdf_lock, Dataset('subset.nc4', memory=response.content) as data:
        values = data[data_point][0, :, :]
    values = [[float(x) + offset for x in value] for value in values]
    return values

def __write_img(year, month, values, data_point):
    to_tif(values, f'{source_folder}/{year}-{month}-{data_point}.tif', is_inverted=True)

def download(start_year=1991, end_year=2020, redownload = False):
    """The monthly mean daily low and high temperatures in C"""
    __download(start_year, end_year, ['T2MMIN', 'T2MMAX'], statistics_collection, temperature_offset, redownload)


def download_wind(start_year=1991, end_year=2020, redownload=False):
    """The monthly mean eastward (U10M) and northward (V10M) 10 m wind in m/s"""
    __download(start_year, end_year, WIND_NAMES, monthly_mean_collection, 0, redownload)


def download_cloud(start_year=1991, end_year=2020, redownload=False):
    """The monthly mean fraction of the sky covered by cloud (0 to 1)"""
    __download(start_year, end_year, [CLOUD_NAME], monthly_radiation_collection, 0, redownload)


def __download(start_year, end_year, data_points, collection, offset, redownload):
    missing = [
        (year, month, data_point)
        for data_point in data_points
        for year in range(start_year, end_year + 1)
        for month in range(1, 13)
        if not os.path.exists(f'{source_folder}/{year}-{month}-{data_point}.tif')
    ]
    if not missing and not redownload:
        return

    if not os.path.exists(credentials_file):
        username = input("NASA Earthdata username: ")
        password = input("NASA Earthdata password: ")
        with open(credentials_file, 'w') as f:
            f.write(username + '\n')
            f.write(password + '\n')
    
    with open(credentials_file, 'r') as f:
        username = f.readline().strip()
        password = f.readline().strip()
    
    os.environ['EARTHDATA_USERNAME'] = username
    os.environ['EARTHDATA_PASSWORD'] = password
    earthaccess.login()

    # TODO: download both T2MMIN and T2MMAX at the same time
    pending = [
        (year, month, data_point)
        for data_point in data_points
        for year in range(start_year, end_year + 1)
        for month in range(1, 13)
    ] if redownload else missing

    def download_month(item):
        year, month, data_point = item
        __write_img(year, month, __get_data(year, month, data_point, collection, offset), data_point)

    with progress("Downloading MERRA-2 data", len(pending)) as pbar:
        # WHY: Each OPeNDAP request spends most of its time waiting on the server, so several run at once
        with ThreadPoolExecutor(max_workers=8) as executor:
            for _ in executor.map(download_month, pending):
                pbar.update(1)
