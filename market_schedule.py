"""Market hours shared by the Windows and Android monitors."""
from datetime import timedelta


def next_poll_open(now):
    morning = now.replace(hour=9, minute=30, second=0, microsecond=0)
    lunch = morning.replace(hour=11)
    afternoon = morning.replace(hour=13, minute=0)
    close = afternoon.replace(hour=15)
    if now.weekday() < 5:
        if morning <= now < lunch or afternoon <= now < close:
            return None
        if lunch <= now < afternoon:
            return afternoon
        if now < morning:
            return morning
        morning += timedelta(days=1)
    while morning.weekday() >= 5:
        morning += timedelta(days=1)
    return morning
