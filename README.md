# LabTracker

Self-hosted personal lab history tracker for private VPS deployments. Registered users sign in to their own isolated workspace, upload lab reports, review extracted rows before saving, and explore interactive trend graphs, panel matrices, rule-based conclusions, and plain-language test descriptions.

## Supported Formats & Roadmap

- **Natively supported (100% deterministic, local, zero AI):**
  - **SGD PDFs** — plain or password-protected portal exports (`qpdf` + `pypdf` + `pdftotext -layout`), including dual SI/Conventional columns (automatically selects Conventional units), flag arrow glyphs, Lab Order ID duplicate checks, and Blood vs. Urine disambiguation.
  - **Scanned PDFs & images** (`.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.tif`, `.tiff`) — local 300 DPI rasterization (`pdftoppm`), Pillow preprocessing, and Tesseract OCR (`tesseract-ocr`) with TSV bounding-box column reconstruction.
  - **`lab-tracker` files** — import and export `<Name>_Lab_Database.xlsx` and `<Name>_Lab_Summary.json`.
- **Future:**
  - Optional **LLM-support for parsing** arbitrary or unstructured lab formats outside the native deterministic parser.

## Deploy with Docker Compose (Dockge)

Create a new stack in **Dockge** (or save as `compose.yaml`) using the published `v0.1.1` image:

```yaml
services:
  labtracker:
    image: ghcr.io/jvsperds/labtracker:v0.1.1
    container_name: labtracker
    restart: unless-stopped
    ports:
      - "${PORT:-8080}:8000"
    environment:
      - APP_SECRET_KEY=${APP_SECRET_KEY}
      - ADMIN_USERNAME=${ADMIN_USERNAME:-admin}
      - ADMIN_PASSWORD=${ADMIN_PASSWORD}
      - ADMIN_DISPLAY_NAME=${ADMIN_DISPLAY_NAME:-Admin}
      - COOKIE_SECURE=${COOKIE_SECURE:-false}
      - ALLOW_REGISTRATION=${ALLOW_REGISTRATION:-false}
      - SEED_DEMO_DATA=${SEED_DEMO_DATA:-false}
      - SESSION_TTL_DAYS=${SESSION_TTL_DAYS:-14}
      - MAX_UPLOAD_MB=${MAX_UPLOAD_MB:-25}
      - DATA_DIR=/data
    volumes:
      - ./data:/data
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s
```

### Example `.env` (for Dockge's `.env` panel)

```env
PORT=8080
APP_SECRET_KEY=replace-with-a-long-random-secret-key
ADMIN_USERNAME=admin
ADMIN_PASSWORD=replace-with-a-strong-password
ADMIN_DISPLAY_NAME=Jasper
COOKIE_SECURE=true
ALLOW_REGISTRATION=false
SEED_DEMO_DATA=false
SESSION_TTL_DAYS=14
MAX_UPLOAD_MB=25
```

> Generate a secret key with: `python -c "import secrets; print(secrets.token_urlsafe(48))"`

### Build Locally from Source

```bash
cp .env.example .env
docker compose up -d --build
```

## Environment Controls

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `8080` | Host port mapped to container port `8000`. |
| `APP_SECRET_KEY` | *(required)* | Secret key used to HMAC-hash session tokens. Change to a long random string in production. |
| `ADMIN_USERNAME` | `admin` | Username for the initial administrator account created on first startup. |
| `ADMIN_PASSWORD` | `changeme123` | Initial password for the admin account (only used when creating the account on first boot; change in-app or before first run). |
| `ADMIN_DISPLAY_NAME` | `Admin` | Display name shown in the dashboard and export filenames for the initial admin. |
| `COOKIE_SECURE` | `false` | Set to `true` when serving over HTTPS (Nginx Proxy Manager, Caddy, Traefik, Cloudflare Tunnel). |
| `ALLOW_REGISTRATION` | `false` | Keeps the site invite-only; admins register additional users in-app under **Registered Users**. |
| `SEED_DEMO_DATA` | `true` (`false` in prod) | Pre-populates the initial admin account with sample multi-date lab results on first startup so graphs can be previewed immediately. |
| `SESSION_TTL_DAYS` | `14` | Number of days a signed-in session cookie remains valid. |
| `MAX_UPLOAD_MB` | `25` | Maximum allowed upload file size in megabytes. |
| `DATA_DIR` | `/data` | Container path for SQLite database and archived original uploads. |

## Persistence & Security

- All state lives under `./data` (`/data` inside the container):
  - `/data/labtracker.db` — SQLite database (WAL mode) for users, sessions, lab results, and upload records.
  - `/data/uploads/<user_id>/<lab_date>/` — archived original uploaded PDFs/images/workbooks.
- Passwords are stored using salted `scrypt` hashes; sessions use `HttpOnly`, `SameSite=Lax` cookies with `X-CSRF-Token` validation on state-changing requests and per-IP login rate limiting.
- Every user's lab results, archived files, and exports are strictly isolated to their own account.
