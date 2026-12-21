# 📡 AT-Deal-Radar

Modularer Deal-Scanner, Sold-Tracker und Markt-Monitor fuer oesterreichische Kleinanzeigen-Plattformen (Start mit **Willhaben**, vorbereitet fuer **Vinted** und **Geizhals-Referenzpreise**) – ausgelegt auf ein **0-€-Cloud-Setup ohne Kreditkarten-Pflicht**:

- **Worker:** Python 3.11+ via GitHub Actions Cron (alle 10 Min)
- **Live-DB (Hot Data):** PostgreSQL (Supabase / Neon Free Tier) – lokaler automatischer Fallback auf SQLite (`local_dev.db`)
- **Kalt-Archiv (Cold Data):** Monatliche `.csv.gz`-Archive (> 30 Tage) auf **Google Drive** + On-Demand-Download-Cache im Dashboard
- **Alerts:** Discord-Webhooks pro Kategorie-Channel (automatischer Terminal-Dry-Run ohne Webhook-URL)
- **Dashboard:** FastAPI + Jinja2/HTMX + Tailwind CSS

---

## 1. Lokaler Schnellstart (out-of-the-box, ohne Accounts!)

Funktioniert sofort lokal mit **SQLite**, **MockAdapter** und **Discord-Dry-Run**:

```bash
# 1. Virtuelle Umgebung erstellen & aktivieren
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1

# 2. Abhaengigkeiten installieren
pip install -r requirements.txt

# 3. Beispiel-Konfiguration kopieren (Standardwerte funktionieren direkt!)
cp .env.example .env

# 4. Datenbank initialisieren + Demo-Suchprofile & Beispiel-Archiv anlegen
python -m app.seed

# 5. Ersten Test-Scan (Baseline) ausfuehren
python -m app.worker --run-once --force

# Optional: 3 weitere Scans ausfuehren, um Preissenkungen & Sold-Tracking (ab 3 missed_scans) zu sehen:
python -m app.worker --run-once --force
python -m app.worker --run-once --force
python -m app.worker --run-once --force

# 6. Dashboard starten
uvicorn app.main:app --reload
```

Danach im Browser oeffnen: **http://127.0.0.1:8000**

---

## 2. Schritt-fuer-Schritt Cloud-Einrichtung (0 €, ohne Kreditkarte)

### Schritt A: Kostenlose PostgreSQL-Datenbank (Supabase oder Neon)
1. Kostenloses Projekt bei **Neon** (1 GB Free) oder **Supabase** (500 MB Free) ohne Kreditkarte anlegen.
2. Die PostgreSQL Connection-URL kopieren (z. B. `postgresql://user:pass@host/neondb?sslmode=require`).
3. Lokal in `.env` als `DATABASE_URL=...` eintragen und einmalig das Schema anlegen:
   ```bash
   python -m app.database
   python -m app.seed
   ```

### Schritt B: Discord-Server & Kategorie-Webhooks
1. Eigenen privaten Discord-Server erstellen und Channels anlegen, z. B.:
   - `#top-deals`, `#price-drops`, `#pokemon`, `#gaming`, `#tech`, `#sonstiges`
2. Pro Channel unter *Channel bearbeiten → Integrationen → Webhooks → Neuer Webhook* die Webhook-URL kopieren.
3. URLs **ausschliesslich** in `.env` (lokal) bzw. als GitHub Secrets eintragen – **niemals** in den Code committen!
4. Die Suchprofile verweisen ueber `discord_webhook_env_key` (z. B. `DISCORD_WEBHOOK_POKEMON`) auf den jeweiligen Secret-Namen.

### Schritt C: Google Drive Archiv (30-Tage Cold Storage)
1. In der Google Cloud Console ein kostenloses Projekt anlegen (keine Kreditkarte fuer Drive API noetig) und die **Google Drive API** aktivieren.
2. Unter *IAM & Verwaltung → Dienstkonten (Service Accounts)* ein Dienstkonto erstellen und einen **JSON-Schluessel** herunterladen (Datei niemals in Git committen!).
3. In Google Drive einen neuen Ordner (z. B. `AT-Deal-Radar-Archive`) erstellen und ihn mit der **E-Mail-Adresse des Service Accounts** (Rolle: *Mitbearbeiter*) teilen.
4. Die **Ordner-ID** aus der Drive-URL (`.../folders/<FOLDER_ID>`) als `GDRIVE_FOLDER_ID` und den JSON-Inhalt als `GDRIVE_SERVICE_ACCOUNT_JSON` hinterlegen.
5. Testlauf ohne Loeschung:
   ```bash
   python -m app.archive --dry-run
   ```

### Schritt D: GitHub Actions & Secrets-Checkliste
Repository auf GitHub pushen (dank `.gitignore` landen weder `.env`, noch `*.db`, noch `archive_cache/` im Repo) und unter **Settings → Secrets and variables → Actions** folgende Secrets anlegen:

| GitHub Secret | Pflicht? | Beschreibung |
|---|---|---|
| `DATABASE_URL` | Ja (Cloud) | PostgreSQL-URI von Supabase oder Neon |
| `DISCORD_WEBHOOK_TOP_DEALS` | Optional | Webhook fuer Top-Deals (Score ≥ 80) |
| `DISCORD_WEBHOOK_PRICE_DROPS` | Optional | Webhook fuer Preissenkungen (≥ 10 %) |
| `DISCORD_WEBHOOK_POKEMON` | Optional | Webhook fuer Kategorie `pokemon` |
| `DISCORD_WEBHOOK_GAMING` | Optional | Webhook fuer Kategorie `gaming` |
| `DISCORD_WEBHOOK_TECH` | Optional | Webhook fuer Kategorie `tech` |
| `DISCORD_WEBHOOK_SONSTIGES` | Optional | Webhook fuer Kategorie `sonstiges` |
| `GDRIVE_FOLDER_ID` | Optional | Google-Drive-Ordner-ID fuer Monats-Archive |
| `GDRIVE_SERVICE_ACCOUNT_JSON` | Optional | Kompletter JSON-Inhalt des Service Accounts |

Die Workflows laufen danach automatisch:
- `.github/workflows/scan.yml` → alle 10 Minuten (auch manuell ueber *Actions → Run workflow* ausloesbar)
- `.github/workflows/archive.yml` → monatlich am 1. um 03:00 UTC

### Schritt E (Optional): Kostenloses Online-Dashboard (Render)
1. Kostenlosen **Web Service** auf Render mit dem GitHub-Repo verbinden (keine Kreditkarte noetig).
2. Build Command: `pip install -r requirements.txt`
3. Start Command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Environment Variables `DATABASE_URL` (und optional `GDRIVE_*` fuer On-Demand-Archive) hinterlegen.

---

## 3. Projektstruktur

```text
at-deal-radar/
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
├── .github/workflows/
│   ├── scan.yml
│   └── archive.yml
└── app/
    ├── config.py              # Env-Konfiguration & SQLite/Postgres-Fallback
    ├── database.py            # SQLAlchemy Engine & Session
    ├── models.py              # 6 Tabellen (inkl. reference_prices & archive_files)
    ├── seed.py                # Demo-Profile & sofort testbares Monats-Archiv
    ├── scoring.py             # 0-100 Deal-Scoring & DB-Median-Berechnung
    ├── notifier.py            # Discord-Webhooks + Rate-Limit + Terminal-Dry-Run
    ├── worker.py              # Zustandsloser CLI-Worker (--run-once) + Sold-Tracker
    ├── archive.py             # 30-Tage-Archivierung + On-Demand-Loader
    ├── main.py                # FastAPI Dashboard (4 Views + HTMX-Endpoints)
    ├── adapters/
    │   ├── base.py            # BasePlatformAdapter & BaseReferenceAdapter
    │   ├── mock_adapter.py    # Realistische AT-Testdaten (Drops & Sold-Simulation)
    │   ├── willhaben_adapter.py # Willhaben __NEXT_DATA__ Parser
    │   ├── vinted_adapter.py  # Vorbereitetes Stub-Interface
    │   └── geizhals_adapter.py # Vorbereitetes Referenzpreis-Interface
    └── templates/             # Jinja2 + HTMX + Tailwind CSS Views
```
