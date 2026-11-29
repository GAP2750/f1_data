"""Weather during qualifying, sprints and races, from the Open-Meteo archive.

The values come from a weather model for the circuit's coordinates, not from
measurements at the track. Results are cached in data/weather/, so only new
sessions are requested. Free for non-commercial use, CC BY 4.0.
"""

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://archive-api.open-meteo.com/v1/archive"
VARIABLES = "temperature_2m,precipitation,wind_speed_10m,weather_code"
HOUR = dt.timedelta(hours=1)
PAUSE = 0.15          # seconds between requests; the limit is 600 per minute
SETTLE_DAYS = 7       # recent values can still be revised, so fetch those again
MAX_FAILURES = 5      # stop asking after this many errors in a row


def window(date, clock, hours, fallback_date, latitude, longitude):
    """The hours to look at for one session, and the place."""
    if date and clock:
        # Start time is known (UTC): take the usual length of the session.
        start = dt.datetime.fromisoformat(f"{date}T{clock}")
        first = start.replace(minute=0)
        last = (start + hours * HOUR).replace(minute=0) + (HOUR if start.minute else 0 * HOUR)
        zone, estimated = "GMT", False
    else:
        # Unknown start time: assume midday to 17:00 local time.
        day = dt.date.fromisoformat(date) if date else fallback_date
        first = dt.datetime.combine(day, dt.time(12))
        last = first + 5 * HOUR
        zone, estimated = "auto", True
    return {
        "latitude": latitude, "longitude": longitude, "zone": zone,
        "first": first.isoformat(timespec="minutes"),
        "last": last.isoformat(timespec="minutes"), "estimated": estimated,
    }


def sessions(db):
    """Every qualifying, sprint and race that has a result, newest first.

    Keys are "year-round" for qualifying, with "-sprint" or "-race" added for
    the other sessions.
    """
    rows = db.execute(
        "SELECT r.year, r.round, r.date, r.time, r.qualifying_date, r.qualifying_time, "
        "r.sprint_race_date, r.sprint_race_time, c.latitude, c.longitude, "
        "EXISTS (SELECT 1 FROM race_data d WHERE d.race_id = r.id "
        "AND d.type = 'QUALIFYING_RESULT'), "
        "EXISTS (SELECT 1 FROM race_data d WHERE d.race_id = r.id "
        "AND d.type = 'RACE_RESULT'), "
        "EXISTS (SELECT 1 FROM race_data d WHERE d.race_id = r.id "
        "AND d.type = 'SPRINT_RACE_RESULT') "
        "FROM race r JOIN circuit c ON c.id = r.circuit_id ORDER BY r.date DESC")
    for (year, round_, date, clock, quali_date, quali_clock, sprint_date, sprint_clock,
         latitude, longitude, has_qualifying, has_race, has_sprint) in rows:
        # Without a known date, qualifying and sprint count as the day before.
        day_before = dt.date.fromisoformat(date) - dt.timedelta(days=1)
        if has_race:
            yield f"{year}-{round_}-race", window(
                date, clock, 2, None, latitude, longitude)
        if has_sprint:
            yield f"{year}-{round_}-sprint", window(
                sprint_date, sprint_clock, 1, day_before, latitude, longitude)
        if has_qualifying:
            yield f"{year}-{round_}", window(
                quali_date, quali_clock, 1, day_before, latitude, longitude)


def summarise(hourly, session):
    """Reduce the hourly values to [sky, temperature, rain, wind, estimated]."""
    times = hourly["time"]
    during = [i for i, t in enumerate(times) if session["first"] <= t <= session["last"]]
    # Precipitation at a timestamp is the total of the hour before it.
    after_start = [i for i in during if times[i] > session["first"]]
    values = {name: [hourly[name][i] for i in (after_start if name == "precipitation" else during)]
              for name in VARIABLES.split(",")}
    if not during or any(v is None for series in values.values() for v in series):
        return None
    rain = round(sum(values["precipitation"]), 1)
    codes = values["weather_code"]
    if rain >= 0.1:
        if any(71 <= c <= 77 or c in (85, 86) for c in codes):
            sky = "snow"
        else:
            sky = "rain" if rain >= 1 else "drizzle"
    else:
        # Dry: take the most common cloud code (0-3) or fog (45, 48).
        dry = [c if c <= 48 else 3 for c in codes]
        code = max(set(dry), key=lambda c: (dry.count(c), c))
        sky = {0: "clear", 1: "mostly-clear", 2: "partly", 3: "cloudy"}.get(code, "fog")
    temperature = round(sum(values["temperature_2m"]) / len(during))
    wind = round(sum(values["wind_speed_10m"]) / len(during))
    return [sky, temperature, rain, wind, int(session["estimated"])]


def request(session):
    query = urllib.parse.urlencode({
        "latitude": session["latitude"], "longitude": session["longitude"],
        "start_date": session["first"][:10], "end_date": session["last"][:10],
        "hourly": VARIABLES, "timezone": session["zone"],
    })
    message = urllib.request.Request(f"{API_URL}?{query}",
                                     headers={"User-Agent": "f1-dashboard"})
    with urllib.request.urlopen(message, timeout=30) as response:
        return summarise(json.load(response)["hourly"], session)


def load_cache(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        print(f"Weercache onleesbaar, opnieuw opbouwen: {path}", file=sys.stderr)
        return {}


def save_cache(path, cache):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(cache, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)


def is_current(entry, session):
    if not entry or entry["session"] != session:
        return False
    age = dt.date.fromisoformat(entry["fetched"]) - dt.date.fromisoformat(session["last"][:10])
    return age.days >= SETTLE_DAYS or entry["fetched"] == dt.date.today().isoformat()


def update(db, path):
    """Fetch missing weather. Problems are reported but never stop the build."""
    cache = load_cache(path)
    today = dt.date.today().isoformat()
    todo = [(key, s) for key, s in sessions(db)
            if s["last"][:10] <= today and not is_current(cache.get(key), s)]
    if not todo:
        return
    print(f"Weer ophalen voor {len(todo)} sessies...", flush=True)
    failures = 0
    for number, (key, session) in enumerate(todo, 1):
        try:
            summary = request(session)
            failures = 0
        except (OSError, ValueError, KeyError) as error:
            failures += 1
            print(f"Weer {key} niet opgehaald: {error}", file=sys.stderr)
            limited = isinstance(error, urllib.error.HTTPError) and error.code == 429
            if limited or failures >= MAX_FAILURES:
                print("Stoppen met weer ophalen; een volgende update gaat verder.",
                      file=sys.stderr)
                break
            continue
        if summary:
            cache[key] = {"session": session, "fetched": today, "weather": summary}
        if number % 50 == 0:
            save_cache(path, cache)
            print(f"  {number} / {len(todo)}", flush=True)
        time.sleep(PAUSE)
    save_cache(path, cache)


def attach(db, path):
    """Cached weather per session key, ignoring entries for a changed session."""
    cache = load_cache(path)
    return {key: cache[key]["weather"] for key, session in sessions(db)
            if key in cache and cache[key]["session"] == session}
