"""Timezone-aware publication planning, independent of machine local time."""
import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def plan(count, timezone='Europe/Vilnius', slots=None, now=None, lead_minutes=30):
    """Use local wall-clock slots; skip nonexistent DST times, choose first fold."""
    zone = ZoneInfo(timezone)
    slots = slots if slots is not None else ['18:00', '20:00']
    if not isinstance(slots, list) or not 1 <= len(slots) <= 12:
        raise ValueError('Укажите от 1 до 12 времён публикации')
    times = []
    for value in slots:
        if not isinstance(value, str) or len(value) != 5 or value[2] != ':':
            raise ValueError('Время должно быть в формате ЧЧ:ММ')
        times.append(dt.time.fromisoformat(value))
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Текущее время должно содержать часовой пояс')
    cutoff = now.astimezone(dt.timezone.utc) + dt.timedelta(minutes=lead_minutes)
    day = cutoff.astimezone(zone).date()
    result = []
    for offset in range(366):
        for clock in sorted(set(times)):
            local = dt.datetime.combine(day + dt.timedelta(days=offset), clock, zone)
            utc = local.astimezone(dt.timezone.utc)
            if utc.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
                continue
            if utc <= cutoff:
                continue
            result.append({'local': local.isoformat(), 'utc': utc.isoformat(), 'timezone': timezone})
            if len(result) == count:
                return result
    raise ValueError('Не удалось построить расписание')
