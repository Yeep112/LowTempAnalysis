"""scipy 用到時才載入（import scipy.signal 在 Windows 上要 0.5–1 秒，放在最上面會拖慢軟體啟動）。
用法和原本一樣：from ..core.lazy import savgol_filter, find_peaks, median_filter, least_squares, curve_fit"""


def savgol_filter(*a, **k):
    from scipy.signal import savgol_filter as f
    return f(*a, **k)


def find_peaks(*a, **k):
    from scipy.signal import find_peaks as f
    return f(*a, **k)


def median_filter(*a, **k):
    from scipy.ndimage import median_filter as f
    return f(*a, **k)


def least_squares(*a, **k):
    from scipy.optimize import least_squares as f
    return f(*a, **k)


def curve_fit(*a, **k):
    from scipy.optimize import curve_fit as f
    return f(*a, **k)


def preload():
    """背景先載入（啟動後閒下來時呼叫）。"""
    import scipy.signal  # noqa: F401
    import scipy.ndimage  # noqa: F401
    import scipy.optimize  # noqa: F401
