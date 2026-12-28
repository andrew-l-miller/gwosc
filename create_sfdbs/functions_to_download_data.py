"""Legacy download functions (preserving the savedir keyword)."""
from gwosc_cw.download import fetch_strain_list
from gwosc_cw.download import download_strain_file as _download


def download_strain_file(download_url, savedir="./"):
    return _download(download_url, savedir)
