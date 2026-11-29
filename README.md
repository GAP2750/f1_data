# F1 Dashboard

Dashboard met uitslagen en standen vanaf 1950 en de baantekeningen van de circuits.

## Gebruik

```bash
python3 -I build.py --serve
```

Dit opent het dashboard op http://127.0.0.1:8026/. Met de knop **Data bijwerken**
haal je de nieuwste data op. Laat de terminal open zolang je het dashboard
gebruikt en stop de server met Ctrl+C. De server is alleen op je eigen computer
bereikbaar. Kies met `--port` een andere poort.

Zonder server kan ook:

```bash
python3 -I build.py     # haalt de nieuwste data op en bouwt het dashboard
open dist/index.html    # de bijwerkknop staat dan uit
```

Alleen Python 3 is nodig, geen extra pakketten. Met `--offline` bouw je opnieuw
uit de al gedownloade bestanden in `data/`.

## Publiceren via GitHub Pages

`.github/workflows/pages.yml` bouwt het dashboard en zet het online: bij elke
push naar `main`, handmatig via het tabblad **Actions**, en op maandag en
donderdag om 12:00 UTC.

Eenmalig instellen:

1. Maak op GitHub een openbare repository en push deze map naar de branch `main`.
2. Kies in de repository bij **Settings > Pages > Build and deployment** als
   bron **GitHub Actions**.
3. Start de workflow via **Actions > Dashboard publiceren > Run workflow**.

De online versie heeft geen bijwerkknop; de workflow doet het bijwerken.

- De weercache `data/weather/weather.json` staat in de repository. De workflow
  commit nieuwe waarden zelf, dus doe `git pull` voordat je lokaal verder werkt.
- GitHub zet geplande workflows in een openbare repository uit na 60 dagen zonder
  activiteit, bijvoorbeeld in de winterstop. Zet hem dan weer aan via **Actions**.
- Mislukt een download, dan blijft de vorige versie van de site online.

## Inhoud

| Onderdeel | Wat je ziet |
|---|---|
| Kerncijfers | Kampioen of leider, verreden races, zeges, aantal winnaars |
| Verloop | Punten na elke ronde, top 6, ook als tabel |
| Stand | Alle coureurs of constructeurs met punten |
| Kalender | Alle races van het seizoen met baantekening en winnaar |
| Racedetail | Baan, circuitgegevens, uitslag van race en sprint |
| Circuitpagina | Klik op een baan: circuitgegevens, plus inklapbare tabellen met racewinnaars en kwalificatie van alle jaren, met baanwijzigingen en weer; de snelste kwalificatietijd per baanversie in het rood |

## Bestanden

- `build.py` - downloadt de data, bouwt `dist/index.html` en draait de lokale server
- `weather.py` - haalt het weer per race en kwalificatie op
- `template.html` - opmaak en grafieken van het dashboard
- `data/` - gedownloade bronbestanden en de weercache
- `.github/workflows/pages.yml` - publiceert naar GitHub Pages
- `dist/` - het gebouwde dashboard

## Bronnen

- [F1DB](https://github.com/f1db/f1db), CC BY 4.0 (naamsvermelding verplicht)
- [f1-circuits](https://github.com/bacinger/f1-circuits), MIT
- [Open-Meteo](https://open-meteo.com/) historisch weerarchief, CC BY 4.0. De
  gratis API is alleen voor niet-commercieel gebruik
  ([voorwaarden](https://open-meteo.com/en/terms)).

## Weer

Het weer is modeldata voor de coördinaten van het circuit, geen meting op de
baan. F1DB kent de starttijden alleen voor recente seizoenen. Voor de rest is
het venster 12:00-17:00 plaatselijke tijd; het dashboard markeert dit als
geschat. Avondraces zonder bekende starttijd krijgen dus het middagweer. Ontbreekt
ook de datum van de kwalificatie, dan geldt de dag vóór de race; een
kwalificatie op een andere dag (bijvoorbeeld uitgesteld door noodweer) krijgt
dan het weer van de verkeerde dag.

De eerste download vraagt ruim tweeduizend sessies op en duurt enkele minuten.
Daarna worden alleen nieuwe en recente sessies opgehaald. Het resultaat staat in
`data/weather/`.

f1-circuits bevat niet alle historische circuits en toont per circuit één
lay-out. Komt er een nieuw circuit bij, dan meldt `build.py` dat; voeg de
koppeling toe aan `CIRCUIT_IDS`.
