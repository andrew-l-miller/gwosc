"""FFT preparation and the existing LALSuite MakeSFTs adapter."""
import numpy as np
from make_sfts.utils import make_cache_file, make_sfts


def fft_from_strain(strain, sample_rate, window=None):
    """Return raw positive-frequency FFT (excluding Nyquist), normd, normw.

    ASD for interior bins is sqrt(2)*normd*normw*abs(FFT).
    No filtering, resampling, gap filling or spectral estimation is implied.
    Supply the exact window used in your analysis; None is rectangular.
    """
    x = np.asarray(strain)
    if (x.ndim != 1 or len(x) < 2 or len(x) % 2 or np.iscomplexobj(x)
            or not np.all(np.isfinite(x)) or not np.isfinite(sample_rate)
            or sample_rate <= 0):
        raise ValueError("Need finite, real, even-length strain and positive sample rate")
    w = np.ones(len(x)) if window is None else np.asarray(window, dtype=float)
    if w.shape != x.shape or not np.all(np.isfinite(w)) or not np.any(w):
        raise ValueError("Invalid window")
    return (np.fft.rfft(x*w)[:-1], np.sqrt(1/(sample_rate*len(x))),
            np.sqrt(len(x)/np.dot(w,w)))
