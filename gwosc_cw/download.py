from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
import time
import requests


def _retry(operation, attempts=12):
    for attempt in range(attempts):
        try:
            return operation()
        except requests.RequestException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status is not None and status not in (408, 429, 500, 502, 503, 504):
                raise
            if attempt == attempts - 1:
                raise
            delay = min(300, 15 * 2**attempt)
            if exc.response is not None:
                header = exc.response.headers.get('Retry-After', '')
                if header.isdigit():
                    delay = max(delay, int(header))
            print(f'Download/request failed: {exc}; retrying in {delay}s', flush=True)
            time.sleep(delay)


def _json(url, session):
    def get():
        with session.get(url, timeout=(60, 120)) as response:
            response.raise_for_status()
            return response.json()
    return _retry(get)


def fetch_run_gps_times(run):
    with requests.Session() as session:
        runs = _json('https://gwosc.org/archive/all/json/', session)['runs']
    if run not in runs:
        raise ValueError(f'Unknown run: {run}')
    return runs[run]['GPSstart'], runs[run]['GPSend']


def fetch_strain_list(run, detector, gps_start=None, gps_end=None):
    if gps_start is None or gps_end is None:
        start, end = fetch_run_gps_times(run)
        gps_start = start if gps_start is None else gps_start
        gps_end = end if gps_end is None else gps_end
    if gps_start >= gps_end:
        raise ValueError('gps_start must precede gps_end')
    url = f'https://gwosc.org/archive/links/{run}/{detector}/{gps_start}/{gps_end}/json/'
    with requests.Session() as session:
        return _json(url, session)['strain']


def download_strain_file(download_url, outdir='./', *, session=None):
    name = Path(urlsplit(download_url).path).name
    if not name or name in ('.', '..'):
        raise ValueError('Invalid filename')
    directory = Path(outdir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if target.is_file() and target.stat().st_size:
        print(f'Skipping existing file: {name}', flush=True)
        return name
    if session is None:
        with requests.Session() as owned:
            return download_strain_file(download_url, outdir, session=owned)

    def transfer():
        temporary = None
        try:
            print(f'Downloading: {name}', flush=True)
            with session.get(download_url, stream=True, timeout=(60, 120), headers={'Accept-Encoding': 'identity'}) as response:
                response.raise_for_status()
                with NamedTemporaryFile(dir=directory, prefix='.download-', delete=False) as stream:
                    temporary = Path(stream.name)
                    for chunk in response.iter_content(chunk_size=1024*1024):
                        if chunk:
                            stream.write(chunk)
                size = temporary.stat().st_size
                expected = response.headers.get('Content-Length')
                if not size or (expected and not response.headers.get('Content-Encoding') and size != int(expected)):
                    raise requests.exceptions.ChunkedEncodingError(f'Incomplete download: {name}')
            temporary.replace(target)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()
    _retry(transfer)
    return name


def download_gwf(channel='O3b_4KHZ_R1', detector='H1', save_dir='./data/', gps_start=None, gps_end=None):
    files = [entry for entry in fetch_strain_list(channel, detector, gps_start, gps_end) if entry['format'] == 'gwf']
    print(f'Found {len(files)} GWF files', flush=True)
    with requests.Session() as session:
        for entry in files:
            download_strain_file(entry['url'], save_dir, session=session)
