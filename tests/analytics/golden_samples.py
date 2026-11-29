"""Reference monthly/yearly buckets for the analytics regression tests.

Provenance: captured by running the *unmodified* production code
(WtBtAnalyst.run_flat and WtBtSnooper.get_bt_closes, which used
resample(rule='M'/'Y', on='time', label='right', closed='right')) against the
fixtures in bt_fixtures.py with pandas 2.3.3 -- the last series that still
accepts the legacy 'M'/'Y' aliases.  pandas 3.1.1 rejects those aliases
("Invalid frequency: M ... Please use 'ME' instead"), so these tuples are the
behavioural baseline the ME/YE migration has to reproduce exactly.

Tuple layout matches bt_fixtures.MONTH_KEYS / YEAR_KEYS:
    (time, profit, maxprofit, maxloss, equity, monthly_profit | annual_profit)
where time is the bucket label as YYYYMM (label='right' => period end).

Every fixture uses capital = 1000.0.
"""

from bt_fixtures import CAPITAL  # noqa: F401  (documented constant)

# --- ROWS_MULTI: several months + a year boundary ---------------------------
# 202401: 10.0, -5.0          -> 5.0
# 202402: 20.0, 5.0           -> 25.0
# 202403: -10.0               -> -10.0
# 202404..202411: empty buckets materialised by resample as 0.0
# 202412: 7.0 (31 Dec edge)   -> 7.0
# 202501: 3.0 (2 Jan)         -> 3.0
MULTI_MONTH = [
    (202401, 5.0, 5.0, -5.0, 1005.0, 0.49999999999998934),
    (202402, 25.0, 7.0, -1.5, 1030.0, 2.487562189054726),
    (202403, -10.0, 0.5, -4.0, 1020.0, -0.9708737864077666),
    (202404, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202405, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202406, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202407, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202408, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202409, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202410, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202411, 0.0, 0.0, 0.0, 1020.0, 0.0),
    (202412, 7.0, 3.0, -1.0, 1027.0, 0.6862745098039191),
    (202501, 3.0, 1.5, -0.5, 1030.0, 0.2921129503407949),
]

# 2024: 10.0 - 5.0 + 20.0 + 5.0 - 10.0 + 7.0 = 27.0; 2025: 3.0
MULTI_YEAR = [
    (202412, 27.0, 15.5, -11.5, 1027.0, 2.6999999999999913),
    (202512, 3.0, 1.5, -0.5, 1030.0, 0.2921129503407949),
]

# --- ROWS_SINGLE: one trade, one bucket -------------------------------------
SINGLE_MONTH = [
    (202402, 12.5, 5.0, -1.5, 1012.5, 1.2499999999999956),
]

SINGLE_YEAR = [
    (202412, 12.5, 5.0, -1.5, 1012.5, 1.2499999999999956),
]

# --- ROWS_BOUNDARY: timestamps exactly on month/year edges ------------------
# 202401312359 -> 202401 (left edge of Feb); 202402290000 and 202402292359 both
# fall in the (2024-01-31, 2024-02-29] bucket because closed='right';
# 202403010000 -> 202403; 202412312359 -> year 2024; 202501010000 -> 2025.
BOUNDARY_MONTH = [
    (202401, 1.0, 0.5, -0.5, 1001.0, 0.09999999999998899),
    (202402, 6.0, 1.0, -1.0, 1007.0, 0.5994005994006013),
    (202403, 8.0, 0.5, -0.5, 1015.0, 0.794438927507457),
    (202404, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202405, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202406, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202407, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202408, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202409, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202410, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202411, 0.0, 0.0, 0.0, 1015.0, 0.0),
    (202412, 16.0, 1.0, -1.0, 1031.0, 1.5763546798029493),
    (202501, 32.0, 1.0, -1.0, 1063.0, 3.1037827352085268),
]

BOUNDARY_YEAR = [
    (202412, 31.0, 3.0, -3.0, 1031.0, 3.0999999999999917),
    (202512, 32.0, 1.0, -1.0, 1063.0, 3.1037827352085268),
]
