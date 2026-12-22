# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
from datetime import datetime, timedelta, timezone
from pathlib import Path


BEIJING = timezone(timedelta(hours=8))


def training_window(stamp, host_id):
    """Return the containing half-open Beijing time window as Unix timestamps."""
    if Path(__file__).with_name('automatic-training.paused').exists():
        return None
    local = datetime.fromtimestamp(stamp, BEIJING)
    weekday = local.weekday()
    if weekday >= 5:
        return None
    evening = 21 if weekday in (0, 1, 3) else 19
    windows = []
    windows.extend(((9, 12), (14, evening)))
    for start, end in windows:
        if start <= local.hour < end:
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
            return (int((midnight + timedelta(hours=start)).timestamp()),
                    int((midnight + timedelta(hours=end)).timestamp()))
    return None
