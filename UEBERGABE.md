# Übergabe: az_dj_lc_app auf einen neuen Laptop (Claude Code)

Stand: 27.12.2026 · Branch `main` ist aktuell bis Commit `ed273ff` (17.12.2026, Comdirect-Börsenauswahl), danach folgt nur dieser Übergabe-Commit.

Diese Datei enthält **keine Geheimnisse**. Die Zugangsdaten stehen nur in `.env`, und die wird separat übergeben (siehe Abschnitt 3).

---

## 1. Was ist das Projekt?

Eine Django-4.2-App (Python 3.12 in Produktion), die auf **Azure Web App `lc-app-live`** läuft. Die Datenbank ist Azure SQL (`mssql-django`, ODBC Driver 18).
Teil-Apps: `fintech` (Hauptapp: Portfolio, Kurse, News, MCP-Server), `recipes` (React-Frontend), `leisure` (Konzerte, Vorschläge, Abstimmung), `tasks` (Task-Registry), `bordkasse`, `turnieranmeldung` (SC Bonn Beuel), `homepage` (u. a. SCBB-Monitor, Jugendschach), `travel`, `chess`, `health`, `telegram_app`, `cowork` (Connector-Prüfungen und Arbeitsprotokoll von Claude Cowork), `core`.

**Die wichtigste Doku ist `CLAUDE.md` im Repo.** Sie liegt im Repo, also hat Claude Code sie auf dem neuen Laptop automatisch. Sie beschreibt alle Apps, Endpunkte, Management-Commands und Konventionen.

## 2. Einrichtung auf dem neuen Laptop

```bash
# Werkzeuge (macOS)
brew install git gh python@3.12 unixodbc
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18 mssql-tools18

# GitHub (Deploy-Reruns gehen über gh)
gh auth login
# SSH-Key für git@github.com einrichten (neuer Key, im GitHub-Account hinterlegen)

# Repo
mkdir -p ~/GIT/django && cd ~/GIT/django
git clone git@github.com:littlecapa/az_dj_lc_app.git
cd az_dj_lc_app
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# .env ins Repo-Root legen (siehe Abschnitt 3), dann:
python manage.py check
python manage.py runserver 0.0.0.0:8864
```

**Lokale Datenbank:** In `.env` zeigt `DBHOST` auf `localhost`. Lokal läuft also ein eigener SQL Server, vermutlich als Docker-Container. Auf dem neuen Laptop gibt es dafür drei Wege:
- einen SQL-Server-Container neu aufsetzen (`mcr.microsoft.com/mssql/server`), die Zugangsdaten aus `.env` übernehmen und `python manage.py migrate` laufen lassen (die DB ist dann leer),
- oder die lokale DB vom alten Laptop als Backup (`.bak`) mitnehmen,
- oder nur gegen Tests arbeiten: `python manage.py test <app>` braucht ebenfalls einen erreichbaren SQL Server.

`DJANGO_ENV` nicht setzen (oder auf `development` setzen), dann lädt `settings.py` die `.env`. In Produktion setzt GitHub Actions bzw. Azure `DJANGO_ENV=production`.

## 3. Die `.env` übergeben

Die Datei enthält echte Schlüssel: DB-Passwort, `SECRET_KEY`, Telegram-Bot-Token, Jira-API-Token, `MCP_*`-Keys, `MCP_TOKEN_ENCRYPTION_KEY` und mehrere Börsen-/API-Keys.

- **Sicher übertragen:** per AirDrop direkt von Laptop zu Laptop, per USB-Stick oder als sichere Notiz/Anhang im Passwort-Manager. **Nicht** per E-Mail, Slack, Telegram oder Cloud-Ordner im Klartext schicken.
- Ablage: `~/GIT/django/az_dj_lc_app/.env`. Sie steht bereits in `.gitignore` (Zeile 145) und wird nie committet.
- Danach `chmod 600 .env` ausführen und die übertragene Kopie (USB-Stick, Download) löschen.
- `MCP_TOKEN_ENCRYPTION_KEY` muss **identisch** bleiben, sonst lassen sich die gespeicherten OAuth-Tokens in `McpConnection` nicht mehr entschlüsseln.
- Hinweis: Die Datei enthält zweimal einen Alpha-Vantage-Key (`APLHA_VANTAGE_API_KEY`, Tippfehler, und `AlphaVantage_API_KEY`). Nicht „aufräumen“, ohne vorher im Code zu prüfen, welcher Name gelesen wird.

**Nicht in `.env`, sondern als GitHub-Secrets bzw. Azure-App-Settings** (kein Umzug nötig, die bleiben serverseitig): `DB_*` für Produktion, `RESOURCE_GROUP`, `APP_NAME`, `TRIGGER_API_KEY`, `COWORK_API_KEY`, Azure-Credentials für den Deploy.

## 4. Weitere Dateien, die nicht im Repo sind (bei Bedarf manuell kopieren)

- `watchlist_aaa_cashkoenige.json`, `watchlist_aaa_zertifikate.json`, `watchlist_nach_crash_unterbewertet.json` (untracked) und `watchlist_neo_cloud.json`: Watchlist-Importdateien.
- `logs/`, `price_update_cron.log`: nur lokale Logs, nicht nötig.
- Die Trigger-Skripte (`trigger_*.sh`, `cron_trigger_price_update.sh`) liegen im Repo. Falls sie einen lokalen Key aus der Umgebung lesen, muss der auf dem neuen Laptop gesetzt sein.

## 5. Arbeitsregeln für Claude Code (bitte beibehalten)

Diese Regeln stehen teils in `CLAUDE.md`, teils nur in meinem lokalen Claude-Memory (`~/.claude/…/memory/`). Das Memory wandert **nicht** mit auf den neuen Laptop, deshalb stehen sie hier:

1. **Commits bündeln.** Model, Migration, View und Admin kommen in *einen* Commit. Jeder Push auf `main` löst einen Azure-Deploy aus, und zwei schnelle Pushes führen zu einem 409-Konflikt.
2. **Commit und Push immer getrennt.** Erst committen und zeigen, was committet wurde. Gepusht wird erst nach ausdrücklichem „push“. Niemals `git commit && git push` in einem Befehl.
3. Ein fehlgeschlagener Deploy wird mit `gh run rerun <run-id>` neu gestartet.
4. Die MCP-Server `/fintech/mcp` und `/leisure/mcp` sind **nur lesend**. Schreiben geht ausschließlich über `/leisure/mcp/write` (`add_suggestions`, `log_task_run`). Die Tests `McpServerTests` und `LeisureMcpTests` erzwingen das.
5. Neue Trigger-Endpunkte nur als kurze Teilläufe bauen (unter dem Gunicorn-Timeout von 180 s, Zeitbudget 120 s).
6. Logging steht in Produktion standardmäßig auf `WARNING`, damit App Insights unter dem Tageslimit von 0,1 GB bleibt.

Tipp: Punkt 2 auf dem neuen Laptop einmal zu Claude sagen („merk dir: commit und push immer getrennt“), dann landet er wieder im Memory. Oder ihn in `CLAUDE.md` aufnehmen.

## 6. Externe Systeme und Zugänge

| Was | Wo |
|---|---|
| Code | GitHub `littlecapa/az_dj_lc_app`, Branch `main` |
| Deploy | GitHub Actions `.github/workflows/main_lc-app-live.yml` (bei jedem Push auf `main`) |
| Geplante Läufe | GitHub Actions `update_prices.yml` (Mo–Fr 4× täglich, Sa 1×), `update_news.yml`, `update_etf_holdings.yml`; zusätzlich cron-job.org für `POST /fintech/trigger/api/<name>/` |
| Hosting | Azure Web App `lc-app-live`, Azure SQL `lcsqlserver-live`, Infrastruktur-Code in `azure_iaac/` |
| Tasks/Anforderungen Rezepte | Jira-Projekt **GTM** auf littlecapa.atlassian.net |
| Anforderungen/UI | Confluence Space MH: Anforderungen Seite 775520269, UI-Prototyp Seite 776929281 |
| Claude-Connectors | Atlassian, GitHub usw. hängen am claude.ai-Account. Nach dem Login auf dem neuen Laptop sind sie da, müssen aber evtl. neu autorisiert werden |

## 7. Offene Punkte

- Comdirect-Kurse: Der 401-Fehler aus dem August ist inzwischen offenbar behoben. Am 17.12.2026 wurde `fintech/apis/services/comdirect.py` weiterentwickelt (Auslandswerte über gettex/Tradegate, Yahoo nur noch als Plausibilitätsprüfung). Ob die 5 damals beim Watchlist-Import gescheiterten ISINs (DE0005933956, JE00B78CGV99, IE00B3YCGJ38, IE000L6ZMMC4, IE0006WW1TQ4) inzwischen drin sind, ist ungeprüft.
- Jugendschach: Die Weiterleitungs-URLs (`NEUE_JUGENDSEITE`/`NEUE_TRAININGSSEITE` in `homepage/jugendschach.py`) müssen nach dem Domain-Umzug der Vereins-Homepage angepasst werden.
- Die drei untracked Watchlist-JSONs entweder committen, löschen oder mitnehmen.

## 8. Erster Prompt auf dem neuen Laptop (Vorschlag)

> Ich arbeite ab jetzt auf diesem Laptop an `~/GIT/django/az_dj_lc_app`. Lies bitte `CLAUDE.md` und `UEBERGABE.md`. Merk dir: Commit und Push immer getrennt, gepusht wird erst auf mein Kommando. Prüf dann, ob `python manage.py check` durchläuft.

## 9. Alten Laptop sauber abschließen

- Vor dem Arbeiten immer `git pull` ausführen. Auf diesem Laptop fehlten zuletzt 9 Commits, die anderswo entstanden waren.
- Sicherstellen, dass nichts ungepusht ist: `git status`, `git log origin/main..main` muss leer sein.
- Wenn der alte Laptop nicht mehr genutzt wird: `.env` dort löschen und den SSH-Key des alten Laptops in GitHub entfernen.
