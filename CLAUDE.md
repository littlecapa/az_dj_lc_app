# az_dj_lc_app — Claude-Hinweise

## Git-Workflow
- **Commits bündeln**: Zusammengehörige Änderungen (Model + Migration + View + Admin) immer in einem einzigen Commit zusammenfassen — niemals einzeln pushen.
- Grund: Jeder Push triggert den Azure-Deploy-Workflow. Zwei schnelle Pushes führen zu einem 409-Konflikt auf Azure.

## Azure-Deployment
- Deploy läuft via GitHub Actions (`.github/workflows/main_lc-app-live.yml`) bei jedem Push auf `main`.
- Manuelles Neu-Starten eines fehlgeschlagenen Runs: `gh run rerun <run-id>`
- `DJANGO_SECRET_KEY` (Azure-App-Setting, nie ins Repo) ist in Produktion Pflicht, sonst startet die App nicht
  (`azureproject/settings.py`). Die Workflows nutzen je Lauf einen Wegwerf-Wert; neue Workflows mit `DJANGO_ENV: production` brauchen ihn auch.
- Preisupdate manuell triggern: `./trigger_price_update.sh`
- ETF-Holdings-Update manuell triggern: `./trigger_etf_holdings.sh`
- News-Update manuell triggern: `./trigger_update_news.sh`

## Django-Struktur
- Hauptapp: `fintech/`
- Portfolio-Export-View: `GET /fintech/export` — Auth via API-Key (`X-Api-Key`) oder Staff-Login
- Kurs-Update: `python manage.py update_prices [--asset-class CLASS] [--isin ISIN] [--dry-run] [--percent X]`
  `--percent X` = Round-Robin-Teillauf: X % der Assets, deren letzter Abrufversuch (`Asset.price_attempted_at`,
  auch bei Fehlschlag gesetzt) am längsten her ist; ignoriert die 1h-Altersgrenze, Zeitbudget 120 s (`--time-budget`),
  danach gelten offene Assets als Timeout. Zählt als regulärer Lauf (TaskRun, Portfolio-Snapshot).
- Maschinelle Trigger: `POST /fintech/trigger/api/<name>/` (`fintech/triggers.py`, Registry `TRIGGERS`), Auth nur
  `Authorization: Bearer <TRIGGER_API_KEY>` (Azure-App-Setting, nie ins Repo) — `FINTECH_API_KEY` und Session gelten
  dort nicht, der Trigger-Key öffnet nichts anderes. Antwort JSON (`updated`/`skipped`/`failed`/`timeout`).
  Trigger: `update_price`, `update_etf_holdings`, `update_news`, `update_week52`, alle mit `?percent=X` (Default 10) =
  gleichnamiger Command mit `--percent X` (Zeitbudget 120 s, `--time-budget`), zählt als regulärer Lauf (TaskRun).
  Reihenfolge außer bei update_prices über `tasks/rotation.py` (`RoundRobinMark` je job/key: nie versucht zuerst,
  dann ältester Versuch; Versuch wird vor der Arbeit vermerkt, wegen Zeitbudget Übersprungenes bleibt vorn).
  Neue Trigger nur als kurze Teilläufe (< Gunicorn-Timeout 180 s). Aufrufer ist cron-job.org (Header im Job).
  Die Leisure-Vorschläge (Claude-Routinen) laufen nicht hier, sondern über den API-Trigger der Routine selbst.
- 52-Wochen-Hoch/Tief: `python manage.py update_week52 [--isin ISIN] [--dry-run] [--percent X]` — holt fehlende oder
  abgelaufene `FiftyTwoWeekRange` (Yahoo, Fallback Comdirect) für Assets mit quantity > 0, `skip_yahoo` und gültige
  Einträge bleiben. Bei `--percent` bezieht sich der Anteil auf alle Assets, gewählt wird nur unter den fälligen.
  Task „52-Wochen-Hoch/Tief aktualisieren“ per Migration `tasks/0010`. `/fintech/overall/` lädt weiterhin lazy nach.
- Portfolio-Historie: `update_prices` speichert nach jedem regulären Lauf (nicht bei `--dry-run`) die Summary von
  `/fintech/winner/` (Investiert, Aktuell, Gesamt %) als `PortfolioSnapshot` (ein Eintrag je Tag, spätere Läufe
  überschreiben). Berechnung gemeinsam in `fintech/services.py` (`winner_rows`/`winner_totals`/`save_portfolio_snapshot`).
  Linienkurven unter `/fintech/history/` (Kachel „Historie“).
- ETF-Holdings-Update: `python manage.py update_etf_holdings [--isin ISIN] [--dry-run]` — holt Top-10-Holdings
  aller gehaltenen ETFs/Fonds via JustETF, pflegt `FondHolding`-Mapping. Legt für Aktien ohne eigene
  Holdings-Zeile einen Dummy-Eintrag (quantity=0) an, damit sie im Aktien-Look-Through
  (`/fintech/overall-stocks/`) mit aktuellem Kurs erscheinen. `Holdings.quantity == 0` ist seitdem ein
  gültiger Dauerzustand (kein Bug) — wird in allen normalen Portfolio-Listen ausgeblendet.
- News-Update: `python manage.py update_news [--min-value 3000] [--dry-run]` — holt News (Yahoo Finance +
  Google News RSS) für Aktien mit Look-Through-Wert (siehe `/fintech/overall-stocks/`) über der Schwelle,
  speichert sie dedupliziert in `NewsArticle`. Feed-Seite: `/fintech/news-feed/` (liest nur die DB, ruft
  nichts live ab).
- ISIN-Wechsel: `python manage.py change_isin ALT NEU [--dry-run] [--skip-attributes]` bzw. Seite
  `/fintech/isin-change/` (Kachel „ISIN-Wechsel“) — zieht ein Asset auf eine neue ISIN um (ISIN ist der PK):
  Kopie anlegen, alle FKs auf Asset generisch umhängen, altes Asset löschen, danach WKN/Symbol/Yahoo-Symbol/Kurs
  neu ermitteln. Logik in `fintech/isin_change.py`; der Dry-Run führt alles aus und rollt zurück.
- Bordkasse: `/bordkasse/` (Törn-Liste) und `/bordkasse/<slug>/` (Kasse, Einkaufsliste, Historie). Neuer Törn
  nur eingeloggt; alles andere frei, solange `Bordkasse_Konfig.Authentifizierung_erforderlich` False ist (Default).
  Daten per JSON-API unter
  `/bordkasse/<slug>/api/…`, Excel-Export `/bordkasse/<slug>/export.xlsx`. Buchungen referenzieren Crew per FK
  (Umbenennen wirkt überall), Löschen ist Soft-Delete, Bearbeitungen landen als `BuchungRevision`.
  Standard-Einkaufsliste in den Tabellen `StandardKategorie`/`StandardArtikel` (Pflege im Admin, Startbestand per Migration 0003).
  `Bordkasse_Konfig.Authentifizierung_erforderlich` (Admin) = True → alle Bordkassen-Seiten und API nur nach Login.
- MCP-Server (nur lesend): `POST /fintech/mcp` (`fintech/apis/mcp_server.py`) und `POST /leisure/mcp`
  (`leisure/mcp_server.py`; alte URL `/events/mcp` ist ein Übergangs-Alias), gemeinsamer Kern `core/mcp_server.py` (`ReadOnlyMcpView`), zustandsloses Streamable HTTP,
  Tools rufen intern die bestehenden lesenden API-Views auf. Auth nur per `Authorization: Bearer <MCP_READONLY_API_KEY>`
  — `FINTECH_API_KEY` und Admin-Session gelten dort bewusst nicht, der MCP-Key öffnet umgekehrt keine anderen Endpunkte.
  Neue Tools auf diesen Servern nur lesend (`get_…`, `readOnlyHint`), sonst schlägt `McpServerTests` bzw. `LeisureMcpTests` fehl.
  Einzige Schreib-Ausnahme: `POST /leisure/mcp/write` (`WriteMcpView`, nur `MCP_WRITE_API_KEY`, der Lese-Key gilt dort nicht
  und umgekehrt) mit `add_suggestions` (kind artist/venue/event, nur in `Suggestion`, nie direkt in die Listen) und `log_task_run`.
- Leisure (früher Events): `Venue` (früher Location), `Artist`, `UpcomingEvent`, Pflege im Admin unter „Leisure“. Die App
  `events` ist nur noch eine leere Hülle für die Migrationshistorie (Daten per `leisure.0002` übernommen) — keine neuen
  Modelle dort. Neue Konzerte schlägt die Cloud-Routine per `add_suggestions` vor (siehe unten); der JSON-Import
  bleibt für manuelle Funde (Format: Tool `get_import_format`,
  `leisure/importer.py`, Schlüssel `venues`/`artists`/`events`; alte Schlüssel `locations`/`location` werden noch angenommen);
  Import manuell im Admin (Upcoming Events → „JSON importieren“) oder `python manage.py import_events <datei> [--dry-run]`.
  Bestehende Venues/Artists werden nur ergänzt (Rating bleibt), Events nicht doppelt angelegt, bei Fehlern wird nichts gespeichert.
  Vorschläge: Claude legt per `add_suggestions` `Suggestion`s an (max. 5; Artists mit `Category` aus fester Liste, Pflege
  im Admin; Venues mit Land; Land und Links im `payload`); Logik in `leisure/suggestions.py` (`KINDS`). Bewertet wird unter
  `/leisure/new_artists`, `/leisure/new_venues` bzw. `/leisure/new_events` (nur Staff, gemeinsames Template
  `new_suggestions.html`): 👍 + Rating → Artist/Venue, 👎 → `rejected` = Blacklist, sonst bleibt offen.
  Konzerte (kind event, max. 30 pro Aufruf, Name „Artist @ Venue, YYYY-MM-DD“, Daten im `payload`): nur bekannte
  Artists; an einer fremden Venue nur Artists mit Rating ≥ 7 (`TOP_ARTIST_RATING`), die Venue wird dann zusätzlich
  als Venue-Vorschlag angelegt und muss vor dem Konzert übernommen werden. 👍 ohne Rating → `UpcomingEvent`,
  👎 = verworfen (wird nicht erneut angenommen).
  Abstimmung mit Freunden: `/leisure/new_events/voting` ist bewusst **öffentlich** (ohne Login, wie Doodle) und zeigt
  offene und übernommene Konzert-Vorschläge ab heute. `EventVote` (je Konzert-`Suggestion` eine Stimme pro Name,
  Name ohne Groß-/Kleinschreibung, 👍/😐/👎 + Kommentar); der Name steht in der Session, nicht in der URL.
  Die Summen erscheinen auf `/leisure/new_events` (Umschalter „Nach Bewertung“ = `?sort=votes`: 👍 minus 👎, dann mehr 👍, dann Datum), alle Stimmen im Admin.
  `get_suggestions` liefert alle Status, damit Abgelehntes und Offenes nicht erneut vorgeschlagen wird.
- Tasks: zentrale Registry in der App `tasks` (`Task`: Name, Prompt, `executor` server/cowork/cloud, Sub-Tasks über
  `parent` + `position`, `interval_hours` für den Health-Check, `parameters` als JSON; `TaskRun` = Log je Lauf). Pflege im Admin.
  MCP `get_tasks`/`get_task` (`tasks/mcp_tools.py`, eingehängt in `/leisure/mcp`) — Cowork Scheduled Tasks holen ihren
  Prompt darüber, Prompt-Änderungen also im Admin, nicht in Cowork. Inaktive Tasks liefert der MCP-Server nicht aus.
  Server-Tasks (`executor=server`, `command` = Management-Command): Commands mit `TrackedCommandMixin`
  (`tasks/runner.py`; aktuell update_prices, update_news, update_etf_holdings, update_week52) schreiben bei jedem regulären Lauf einen
  `TaskRun` — Dry-Run/Teilläufe (`untracked_options`) nicht; hängende Läufe > 30 Min gelten als Timeout.
  Claude-Tasks (cowork/cloud) melden ihre Läufe selbst per MCP `log_task_run`.
  Übersicht `/tasks/` (nur Staff): rot = letzter Lauf fehlgeschlagen oder überfällig (Intervall + 25 %, nur `run_days`).
- Cowork: App `cowork`, Übersicht `/cowork/` (nur Superuser). Claude Cowork meldet Connector-Prüfungen (`ConnectorCheck`,
  ok/error) und die tägliche Arbeit (`WorkLog`, ok/partial/error) per REST (`POST /cowork/api/checks`,
  `POST /cowork/api/worklog`) oder MCP (`POST /cowork/mcp`, Tools `log_connector_checks`/`log_work`). Logik gemeinsam in
  `cowork/services.py`. Auth nur `Authorization: Bearer <COWORK_API_KEY>` (Azure-App-Setting, nie ins Repo); der Key
  kann nur melden, nichts lesen. Fehlgeschlagene Prüfungen eines Aufrufs gehen als eine Telegram-Nachricht raus
  (Trigger `cowork_connector_check`), das Arbeitsprotokoll löst keine Meldung aus.
- Jugendschach: `/jugendschach/` und `/jugendschach/training/` leiten seit 30.11.2026 per 302 auf die Jugend- bzw.
  Trainingsseite der neuen Vereins-Homepage weiter (`NEUE_JUGENDSEITE`/`NEUE_TRAININGSSEITE` in
  `homepage/jugendschach.py`, nach dem Domain-Umzug anpassen). Die frühere Übergangsseite (Templates und Daten unten)
  ist damit nicht mehr erreichbar, aber noch vorhanden. Inhalte stehen als Daten in `homepage/jugendschach.py` (Übersicht: Training-Kachel,
  5. Mannschaft, U16 mit Rallly-Umfrage + Ergebnisseite, Vereinsinfo). Gemeinsamer Kopf (Logo, Überschrift,
  Kontakt-Kachel) `_jugendschach_header.html`, Kachel-Vorlage `_jugendschach_tile.html`; `'url': None` zeigt „Link folgt“.
  Flyer und Formulare liegen als PDFs in Google Drive (Links im Modul).
  Kachel „Nächste Termine“ neben dem Training: die nächsten 2 aktiven `JugendTermin`e ab heute (Pflege im Admin,
  Datum/Uhrzeit ohne Zeitzone = Ortszeit; optional Gegner und Links), Startdaten per Migration `homepage.0014`.
- SCBB-Monitor: `/scbb/` (öffentlich) zeigt Erreichbarkeit und Antwortzeiten der Vereins-Homepages, links neu
  (WordPress bei IONOS), rechts alt (scbb.de); URLs in `SCBB_TARGETS` (`homepage/views.py`), `ScbbCheck.site` = neu/alt.
  `POST /scbb/check/` prüft beide parallel (Drossel 5 s je Seite): je Seite 3 Aufrufe (`SCBB_CHECK_SAMPLES`, Timeout 10 s),
  gespeichert werden Median der Gesamtzeit (`response_time_ms`) und der Serverzeit bis zu den Headern (`server_time_ms`,
  `response.elapsed`). Ein Timeout wird einmal wiederholt (kalter Start bei IONOS): klappt die Wiederholung, zählt der
  Check als erreichbar mit `cold_start=True` (Timeout-Aufruf nicht im Median), Fehler erst beim zweiten Timeout.
  Nach `SCBB_CHECK_BUDGET` (25 s) startet kein weiterer Aufruf. Worst Case bleibt unter dem curl-Limit 40 s von `trigger_price_update.sh`/`update_prices.yml`, die den Check mit aufrufen.
- Turnieranmeldung (SC Bonn Beuel): App `turnieranmeldung`, Voranmeldung zu Blitz- (1. Dienstag) und
  Schnellschachturnieren (2. Dienstag). Die Oberfläche für Spieler liegt **nicht** hier, sondern als Widget auf der
  Vereins-Homepage (Repo homepage_scbb, `theme/scbb/assets/js/anmeldung.js`); hier nur REST-API, Admin und Export.
  API öffentlich, ohne Login, CSRF aus: `GET /turnieranmeldung/api/turniere/?art=blitz|schnellschach` (das nächste
  aktive Turnier je Art, `ANZAHL_TURNIERE` mit Teilnehmern; legt fehlende Turniere der nächsten 70 Tage nach der Regel an,
  abgesagte = `aktiv=False` bleiben abgesagt), `POST …/api/turniere/<id>/anmelden/`,
  `POST …/api/anmeldungen/<id>/aendern/` und `…/abmelden/`. Kennwort für Ändern/Abmelden ist das Geburtsdatum
  (Eingabe TT.MM.JJJJ, TTMMJJJJ geht auch; nur als Hash in `Anmeldung.geburtsdatum_hash`, nie in API oder Export); nach 5 Fehlversuchen 15 Min
  Sperre. Abmelden ist Soft-Delete. Online-Anmeldung bis Turniertag 18:00 (`Turnier.anmeldeschluss`).
  Jede Änderung (Spieler, Admin, Fehlversuch, Löschen) als `Protokoll` (vorher/nachher als JSON, nicht änderbar).
  CORS: Vereinsdomains in `SCBB_ANMELDUNG_ORIGINS` (settings) gelten **nur** für `/turnieranmeldung/api/`
  (`turnieranmeldung/cors.py`, Signal von django-cors-headers); `azureproject/production.py` setzt `MIDDLEWARE`
  neu und muss `CorsMiddleware` selbst enthalten (Test prüft das). Admin (Django-Admin, Superuser oder Gruppe „Turnierleitung“)
  darf alles; Geburtsdatum neu setzen über das Feld im Anmeldungs-Formular. Swiss-Chess-Export
  `/turnieranmeldung/turnier/<id>/export/` (Recht `view_turnier`) — Swiss-Chess-Teilnehmerformat LST laut Handbuch
  (21 Felder in `"…"`, `;`, keine Kopfzeile, cp850; Wertungszahl als nationale Wertungszahl, Geburtsdatum leer).
  Teilnehmer-JSON von Swiss-Chess ist nicht dokumentiert (nur Paarungen) — erst mit Beispieldatei umsetzen.
  Alle Spielerfelder sind Pflicht (API und Admin-Formular; im Modell optional wegen Altdaten).
- Übersicht: `/menue/` listet alle Bereiche als Kacheln (`homepage/menu.py`, `SECTIONS` mit Zugriffsstufe
  public/login/staff/superuser — gezeigt wird nur, was der Benutzer öffnen darf). Neue Bereiche dort eintragen.
  Kachel-Stil gemeinsam in `homepage/_tiles_style.html` (Fintech, Leisure, Menü). `/leisure/` ist die
  Leisure-Kachelseite, nur für den Superuser (ohne Login → Anmeldung); öffentlich bleibt nur `/leisure/new_events/voting` selbst.
- Zugriff: private Bereiche (Fintech, Tasks, Leisure-Verwaltung, MCP, Jira, Telegram, Blutdruck, API-Übersicht,
  Rezepte schreiben) nur für den **Superuser** (`core/access.py`: `superuser_required`, `SuperuserRequiredMixin`,
  `is_owner`) — `is_staff` allein reicht nie. Staff-Konten bekommen Rechte nur über Gruppen im Django-Admin,
  z. B. Gruppe „Turnierleitung“ (alle Rechte auf die Turnieranmeldung, Migration `turnieranmeldung/0003`, Konto
  `Basilius` ohne nutzbares Passwort angelegt; Passwort/E-Mail setzt der Inhaber im Admin). Swiss-Chess-Export und
  Menükachel prüfen `turnieranmeldung.view_turnier`. `TurnierleitungTests` prüft, dass das Konto nichts Privates sieht.
- Fintech-Zugriff: alle Seiten/APIs unter `/fintech/` nur mit Superuser-Login oder `X-Api-Key`;
  Ausnahmen: der Demo-Bereich `/demo/fintech/` und `/fintech/trigger/api/` (nur `TRIGGER_API_KEY`). `fintech/tests.py` prüft das für jede URL automatisch.
