#!/usr/bin/env python3
"""Download F1DB, f1-circuits and weather and build a self-contained dashboard.

    python3 -I build.py            download the latest data, then build
    python3 -I build.py --offline  build from the files already in data/
    python3 -I build.py --serve    open the dashboard with a working update button

Standard library only.
"""

import argparse
import datetime as dt
import http.server
import io
import json
import os
import shutil
import sqlite3
import sys
import threading
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.append(str(ROOT))  # python3 -I does not add the script folder itself
import weather  # noqa: E402

DB_PATH = ROOT / "data" / "f1db" / "f1db.db"
GEOJSON_PATH = ROOT / "data" / "circuits" / "f1-circuits.geojson"
WEATHER_PATH = ROOT / "data" / "weather" / "weather.json"
TEMPLATE_PATH = ROOT / "template.html"
OUTPUT_PATH = ROOT / "dist" / "index.html"

F1DB_URL = "https://github.com/f1db/f1db/releases/latest/download/f1db-sqlite.zip"
GEOJSON_URL = "https://raw.githubusercontent.com/bacinger/f1-circuits/master/f1-circuits.geojson"

# f1-circuits id -> F1DB circuit id
CIRCUIT_IDS = {
    "ae-2009": "yas-marina", "ar-1952": "buenos-aires", "at-1969": "spielberg",
    "au-1953": "melbourne", "az-2016": "baku", "be-1925": "spa-francorchamps",
    "bh-2002": "bahrain", "br-1940": "interlagos", "br-1977": "jacarepagua",
    "ca-1978": "montreal", "cn-2004": "shanghai", "de-1927": "nurburgring",
    "de-1932": "hockenheimring", "es-1991": "catalunya", "es-2026": "madring",
    "fr-1960": "magny-cours", "fr-1969": "paul-ricard", "gb-1948": "silverstone",
    "hu-1986": "hungaroring", "it-1914": "mugello", "it-1922": "monza",
    "it-1953": "imola", "jp-1962": "suzuka", "mc-1929": "monaco",
    "mx-1962": "mexico-city", "my-1999": "sepang", "nl-1948": "zandvoort",
    "pt-1972": "estoril", "pt-2008": "portimao", "qa-2004": "lusail",
    "ru-2014": "sirius", "sa-2021": "jeddah", "sg-2008": "marina-bay",
    "tr-2005": "istanbul", "us-1909": "indianapolis", "us-1956": "watkins-glen",
    "us-2012": "austin", "us-2022": "miami", "us-2023": "las-vegas",
    "za-1961": "kyalami",
}


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "f1-dashboard"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def replace_file(path, content):
    """Write via a temporary file so a failed run keeps the previous copy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def download():
    if shutil.disk_usage(ROOT).free < 300e6:
        raise RuntimeError("Te weinig vrije schijfruimte (minimaal 300 MB nodig).")
    print("F1DB downloaden...")
    with zipfile.ZipFile(io.BytesIO(fetch(F1DB_URL))) as archive:
        # Read only the one member we need; never extract arbitrary paths.
        replace_file(DB_PATH, archive.read("f1db.db"))
    print("f1-circuits downloaden...")
    content = fetch(GEOJSON_URL)
    json.loads(content)  # fail before overwriting if this is not valid JSON
    replace_file(GEOJSON_PATH, content)
    db = open_database()
    try:
        weather.update(db, WEATHER_PATH)
    finally:
        db.close()


def open_database():
    return sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)


def load_tracks():
    features = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))["features"]
    tracks = {}
    for feature in features:
        source_id = feature["properties"]["id"]
        circuit_id = CIRCUIT_IDS.get(source_id)
        if circuit_id is None:
            print(f"Let op: nieuw circuit in f1-circuits zonder koppeling: {source_id} "
                  f"({feature['properties'].get('Name')}). Voeg het toe aan CIRCUIT_IDS.",
                  file=sys.stderr)
            continue
        if feature["geometry"]["type"] != "LineString":
            continue
        tracks[circuit_id] = [[round(p[0], 6), round(p[1], 6)]
                              for p in feature["geometry"]["coordinates"]]
    return tracks


def load_database():
    db = open_database()
    conditions = weather.attach(db, WEATHER_PATH)
    db.row_factory = sqlite3.Row

    def names(table):
        return {r["id"]: r["name"] for r in db.execute(f"SELECT id, name FROM {table}")}

    drivers = names("driver")
    constructors = names("constructor")
    engines = names("engine_manufacturer")
    grands_prix = {r["id"]: r for r in db.execute("SELECT * FROM grand_prix")}
    circuits = {
        r["id"]: {
            "name": r["full_name"], "place": r["place_name"], "country": r["country"],
            "type": r["type"], "previous": r["previous_names"],
        }
        for r in db.execute(
            "SELECT c.*, n.name AS country FROM circuit c "
            "JOIN country n ON n.id = c.country_id")
    }

    seasons = {}
    races = {}
    for r in db.execute("SELECT * FROM race ORDER BY year, round"):
        grand_prix = grands_prix[r["grand_prix_id"]]
        race = {
            "round": r["round"], "date": r["date"],
            "name": grand_prix["full_name"], "short": grand_prix["short_name"],
            "abbr": grand_prix["abbreviation"], "circuit": r["circuit_id"],
            "length": r["course_length"], "turns": r["turns"],
            "laps": r["laps"] or r["scheduled_laps"],
            "distance": r["distance"] or r["scheduled_distance"],
            "layout": r["circuit_layout_id"], "direction": r["direction"],
            "format": r["qualifying_format"],
            "result": [], "sprint": [], "qualifying": [],
            "qualifyingWeather": conditions.get(f"{r['year']}-{r['round']}"),
            "raceWeather": conditions.get(f"{r['year']}-{r['round']}-race"),
            "sprintWeather": conditions.get(f"{r['year']}-{r['round']}-sprint"),
        }
        races[r["id"]] = race
        season = seasons.setdefault(r["year"], {"races": [], "drivers": {}, "constructors": {}})
        season["races"].append(race)

    # Result row: [position, driver, constructor, grid, laps, time/gap/reason,
    #              points, pole, fastest lap]
    for r in db.execute(
            "SELECT * FROM race_data WHERE type IN ('RACE_RESULT', 'SPRINT_RACE_RESULT') "
            "ORDER BY race_id, type, position_display_order"):
        key = "result" if r["type"] == "RACE_RESULT" else "sprint"
        outcome = r["race_time"] or r["race_gap"] or r["race_reason_retired"] or ""
        races[r["race_id"]][key].append([
            r["position_text"], r["driver_id"], r["constructor_id"],
            r["race_grid_position_text"], r["race_laps"], outcome, r["race_points"],
            1 if r["race_pole_position"] else 0, 1 if r["race_fastest_lap"] else 0,
        ])

    # Qualifying row: [position, driver, constructor, single time, Q1, Q2, Q3, laps]
    for r in db.execute(
            "SELECT * FROM race_data WHERE type = 'QUALIFYING_RESULT' "
            "ORDER BY race_id, position_display_order"):
        races[r["race_id"]]["qualifying"].append([
            r["position_text"], r["driver_id"], r["constructor_id"],
            r["qualifying_time"], r["qualifying_q1"], r["qualifying_q2"],
            r["qualifying_q3"], r["qualifying_laps"],
        ])

    # Final (or current) standings per season.
    for r in db.execute(
            "SELECT * FROM season_driver_standing ORDER BY year, position_display_order"):
        seasons[r["year"]]["drivers"][r["driver_id"]] = {
            "id": r["driver_id"], "name": drivers[r["driver_id"]],
            "pos": r["position_text"], "points": r["points"],
            "champion": bool(r["championship_won"]), "team": "", "progress": {},
        }

    # A constructor can score separately with different engine suppliers.
    constructor_rows = list(db.execute(
        "SELECT * FROM season_constructor_standing ORDER BY year, position_display_order"))
    entries = {}
    for r in constructor_rows:
        entry = (r["year"], r["constructor_id"])
        entries[entry] = entries.get(entry, 0) + 1
    for r in constructor_rows:
        key = f"{r['constructor_id']}|{r['engine_manufacturer_id']}"
        name = constructors[r["constructor_id"]]
        if entries[(r["year"], r["constructor_id"])] > 1:
            name += f" ({engines[r['engine_manufacturer_id']]})"
        seasons[r["year"]]["constructors"][key] = {
            "id": key, "name": name, "pos": r["position_text"], "points": r["points"],
            "champion": bool(r["championship_won"]), "progress": {},
        }

    # Standings after each round, for the progression chart.
    for table, group, key_of in (
        ("race_driver_standing", "drivers", lambda r: r["driver_id"]),
        ("race_constructor_standing", "constructors",
         lambda r: f"{r['constructor_id']}|{r['engine_manufacturer_id']}"),
    ):
        for r in db.execute(
                f"SELECT s.*, race.year, race.round FROM {table} s "
                "JOIN race ON race.id = s.race_id"):
            entrant = seasons[r["year"]][group].get(key_of(r))
            if entrant:
                entrant["progress"][r["round"]] = r["points"]

    # A driver's team is the one from their most recent start of the season.
    for season in seasons.values():
        for race in season["races"]:
            for row in race["sprint"] + race["result"]:
                if row[1] in season["drivers"]:
                    season["drivers"][row[1]]["team"] = constructors[row[2]]
        season["drivers"] = list(season["drivers"].values())
        season["constructors"] = list(season["constructors"].values())

    db.close()

    rows = [row for race in races.values()
            for key in ("result", "sprint", "qualifying") for row in race[key]]
    used_drivers = {row[1] for row in rows}
    used_teams = {row[2] for row in rows}
    return {
        "seasons": seasons,
        "circuits": circuits,
        "driverNames": {i: drivers[i] for i in sorted(used_drivers)},
        "teamNames": {i: constructors[i] for i in sorted(used_teams)},
    }


def build():
    data = load_database()
    data["tracks"] = load_tracks()
    data["built"] = dt.date.today().isoformat()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # Keep data from closing the surrounding <script> element.
    payload = payload.replace("<", "\\u003c")
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    replace_file(OUTPUT_PATH, template.replace("__F1_DATA__", payload).encode("utf-8"))

    latest = max(
        ((year, race) for year, season in data["seasons"].items()
         for race in season["races"] if race["result"]),
        key=lambda item: item[1]["date"])
    print(f"Klaar: {OUTPUT_PATH} ({OUTPUT_PATH.stat().st_size / 1e6:.1f} MB)")
    print(f"Laatste uitslag: {latest[0]} ronde {latest[1]['round']}, "
          f"{latest[1]['name']} ({latest[1]['date']})")
    return {"year": latest[0], "round": latest[1]["round"], "name": latest[1]["name"]}


update_lock = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    """Serves the dashboard and handles the update button. Local use only."""

    def reply(self, status, body, content_type="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local_host(self):
        """Reject other host names, which blocks DNS rebinding."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.local_host():
            self.reply(403, {"error": "Niet toegestaan"})
        elif self.path.split("?")[0] in ("/", "/index.html"):
            self.reply(200, OUTPUT_PATH.read_bytes(), "text/html")
        else:
            self.reply(404, {"error": "Niet gevonden"})

    def do_POST(self):
        # Other websites cannot send this custom header to us: the browser
        # would first ask permission (CORS preflight), which we never grant.
        origin = self.headers.get("Origin")
        if (not self.local_host() or self.headers.get("X-F1-Update") != "1"
                or origin not in (None, f"http://{self.headers.get('Host')}")):
            self.reply(403, {"error": "Niet toegestaan"})
        elif self.path != "/api/update":
            self.reply(404, {"error": "Niet gevonden"})
        elif not update_lock.acquire(blocking=False):
            self.reply(409, {"error": "Er loopt al een update."})
        else:
            try:
                download()
                status, body = 200, {"latest": build()}
            except Exception as error:
                print(f"Update mislukt: {error!r}", file=sys.stderr)
                status, body = 500, {"error": str(error)}
            finally:
                update_lock.release()
            self.reply(status, body)


def serve(port, open_browser):
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as error:
        sys.exit(f"Kan poort {port} niet gebruiken ({error.strerror}). "
                 "Kies een andere met --port.")
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Dashboard: {url}  (stoppen met Ctrl+C)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nGestopt.")
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true",
                        help="niet downloaden, gebruik de bestanden in data/")
    parser.add_argument("--serve", action="store_true",
                        help="start een lokale server met een werkende bijwerkknop")
    parser.add_argument("--port", type=int, default=8026,
                        help="poort voor --serve (standaard 8026)")
    parser.add_argument("--no-browser", action="store_true",
                        help="bij --serve de browser niet openen")
    args = parser.parse_args()
    have_data = DB_PATH.exists() and GEOJSON_PATH.exists()
    # --serve starts from the local files; the button fetches new data.
    if not args.offline and not (args.serve and have_data):
        download()
    for path in (DB_PATH, GEOJSON_PATH):
        if not path.exists():
            sys.exit(f"Ontbreekt: {path}. Draai eerst zonder --offline.")
    build()
    if args.serve:
        serve(args.port, not args.no_browser)


if __name__ == "__main__":
    main()
