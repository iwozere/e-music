# Project Specification: MySpotify Home Server (v3.0 - Final)

## 1. Project Overview
Build a self-hosted music streaming ecosystem for Raspberry Pi 5 (Ubuntu). The system must consolidate local MP3 files with external streaming (YouTube) into a unified library with personal playlists and smart caching.

## 2. Infrastructure & Networking
- **Hardware:** Raspberry Pi 5 with internal SSD.
- **Domain / HTTPS:** Your public hostname (e.g. `e-music.win`) is configured at the edge (DNS, TLS, tunnel). This repo does **not** run `cloudflared` or Caddy; those typically live in a separate stack such as **pi-infra**.
- **This Compose file:** Defines the **backend** and **db-init** only. Optional external network **`infra-net`** lets a reverse proxy on that network forward to **`backend:8000`** by service name.
- **App configuration:** Use **`PUBLIC_API_BASE_URL`** in `.env` when clients reach the API on a public `https://…` host while the app sees an internal `Host` header. The backend does **not** read tunnel tokens (`CLOUDFLARE_TUNNEL_TOKEN` is not an application setting).

### Optional `.env` (proxy + YouTube)

- **`PUBLIC_API_BASE_URL`**: Public `https://…` origin of the API for signed stream URLs when the app is reached via an internal URL behind a reverse proxy.
- **`YTDLP_COOKIES_FILE`**, **`YTDLP_YOUTUBE_PLAYER_CLIENT`**, **`YTDLP_EXTRA_ARGS`**: Tune server-side YouTube extraction (see `backend/app/config.py` and `app/services/streamer.py`).

## 3. Storage & Disk Management
- **Root Directory:** `/share/e-music` (On system SSD, accessible via local network).
- **Directory Structure:**
    - `/share/e-music/library`: Source for local MP3 files.
    - `/share/e-music/cache`: Permanent storage for streamed tracks (No auto-cleanup).
    - `/share/e-music/db`: Storage for SQLite database.
- **Requirement:** Ensure Docker volumes are mapped correctly to these persistent paths.

## 4. Authentication (Google OAuth2)
- **Status:** Open registration for family members.
- **Client ID:** .env file, variable GOOGLE_CLIENT_ID
- **Client Secret:** .env file, variable GOOGLE_CLIENT_SECRET
- **Redirect URI:** Match `.env` `GOOGLE_REDIRECT_URI`, e.g. `https://api.e-music.win/api/v1/auth/callback` (see [local-setup.md](local-setup.md), Google OAuth section).
- **Security:** Use JWT for session management.

## 5. Backend Requirements (FastAPI)
- **Consolidated Search:** Query local SQLite metadata and YouTube Music API simultaneously.
- **Streaming Proxy:** Stream YouTube audio via `yt-dlp` while caching the file to `/share/e-music/cache` on the fly.
- **Metadata:** Use `FFmpeg` to read/write tags for local and cached files.

## 6. Mobile & Cross-Platform Goals
- **Framework:** Flutter (Recommended for Android + future iOS/Web support).
- **Features:** Background playback, media notification controls, and offline metadata sync.

## 7. Docker Compose — status, logs, and troubleshooting

Run these from the project root where `docker-compose.yml` lives (for example `/opt/apps/e-music`). Compose V2 uses `docker compose` (space); older installs may use `docker-compose` (hyphen).

### Status and processes

- **Service summary (intended state, ports, health):**  
  `docker compose ps`

- **All running containers (any project):**  
  `docker ps`  
  `docker ps -a` (includes stopped)

- **Live resource use (CPU, memory, I/O):**  
  `docker stats`  
  `docker stats --no-stream` (one snapshot)

### Logs

- **Tail all services:**  
  `docker compose logs --tail=100`

- **Follow logs (Ctrl+C to stop):**  
  `docker compose logs -f --tail=50`

- **Backend only:**  
  `docker compose logs --tail=80 backend`

- **Timestamped lines:**  
  `docker compose logs -f -t backend`

### Lifecycle

- **Start in background:**  
  `docker compose up -d`

- **Recreate containers after `.env` or image changes:**  
  `docker compose up -d --force-recreate`

- **Rebuild backend image and start:**  
  `docker compose build --pull backend`  
  `docker compose up -d backend`

- **After changing web UI files** (`backend/app/static/*.js`, `index.html`, `style.css`, etc.):  
  Those assets are **baked into the backend image** at build time (see `backend/Dockerfile`). **Restarting the Pi or container alone is not enough** if the image still contains old files.

  1. Bump the `?v=…` query strings in `backend/app/static/index.html` whenever you change static assets so browsers do not keep an old cached `main.js` / `ui.js`.
  2. Rebuild and recreate the backend container:
     ```bash
     docker compose build --pull backend
     docker compose up -d --force-recreate backend
     ```
  3. **Verify** the running image serves the new bundle (example: search for a string you added, or the current app version in `main.js`):
     ```bash
     docker compose exec backend grep -n paginatedViews /app/app/static/main.js
     ```
     (Adjust `/app/app/static` if your image layout differs; use `docker compose exec backend sh` and `find` if unsure.)

- **Stop:**  
  `docker compose stop`

- **Stop and remove containers (not volumes):**  
  `docker compose down`

### Networking and names

- **List Compose networks (find `*_myspotify-network`):**  
  `docker network ls | grep myspotify`

- **Inspect a network (substitute real name from `ls`):**  
  `docker network inspect e-music_myspotify-network`

### One-off commands inside a container

- **Shell in backend (image must include a shell):**  
  `docker compose exec backend sh`  
  or `docker compose exec backend bash` if available.

- **Tunnel / edge:** If `cloudflared` runs in **pi-infra**, use that project’s docs to inspect or debug it; this compose stack has no `tunnel` service.

### Disk and cleanup

- **Docker disk usage:**  
  `docker system df`

- **Prune unused images (frees space; use with care):**  
  `docker image prune -f`

### Quick local health checks (on the host)

- **Backend directly (uvicorn):**  
  `docker compose exec backend curl -sS -i http://127.0.0.1:8000/health`  
  (Public HTTP routing is configured in the **pi-infra** reverse proxy, not in this compose file.)

### YouTube streaming (`yt-dlp` / EJS)

If logs show **Signature solving failed**, **n challenge solving failed**, **Only images are available**, or **Requested format is not available**, YouTube is serving challenges that require **EJS** (embedded JS solvers) plus a **JavaScript runtime**.

- The **backend Docker image** installs **Deno** and uses **`yt-dlp[default]`** (includes `yt-dlp-ejs`). Rebuild after pulling changes:  
  `docker compose build --pull backend && docker compose up -d backend`
- **Verify inside the container:**  
  `docker compose exec backend sh -c "deno --version && yt-dlp --version"`  
- **Cookies** (often needed from datacenter IPs): export `cookies.txt` from a logged-in browser and set **`YTDLP_COOKIES_FILE`** in `.env` to its path **inside the container** (mount the file or bake it into a path you pass through `environment:`). See [yt-dlp EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS) and [PO Token Guide](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide) if mweb formats still 403.

#### Resolved: YouTube playback failures (December 2026)

**Status:** resolved on 2026-12-13 in v2.9.31 and v2.9.32. No 403 lines seen on the Pi after deploying v2.9.32.

| Symptom in logs | Cause | Fix |
|-----------------|-------|-----|
| `yt_resolver: extract_info failed` | yt-dlp 2026.8.19 could not solve the challenge in YouTube's current player. | v2.9.31 (`c18af05`): yt-dlp 2026.12.12 or newer, and `YTDLP_YOUTUBE_PLAYER_CLIENT=default`. |
| `feeder errors … upstream 403`, then `falling back to legacy subprocess` | YouTube issued audio URLs a few seconds before they went live. | v2.9.32 (`c553c43`): retry the same URL until its `available_at` time (`STREAM_AVAILABILITY_*` settings). |

If it comes back:

- **`extract_info failed`:** the cause is now on the same log line. First check for a newer yt-dlp, raise its minimum version in `backend/requirements.txt` (otherwise Docker can reuse the cached install), and rebuild.
- **`early url wait … status=206`:** normal; the retry worked.
- **`early url wait … status=403`:** YouTube still refused the URL after the wait. Check yt-dlp and the cookies.

### Version

- **Compose plugin:**  
  `docker compose version`

- **Docker Engine:**  
  `docker version`

---

## Admin access and maintenance

### Setting up the admin role

Add your email to `.env` on the server:

```
ADMIN_EMAILS=your@email.com
```

Restart the container — `ensure_admin_roles()` runs on startup and upgrades your DB row automatically:

```bash
docker compose up -d --force-recreate backend
```

Then log out and back in to get a fresh JWT that carries the `admin` role (see below).

### Getting your JWT token

Open the app in a browser, open **DevTools → Application → Local Storage**, find the entry for the app's origin, and copy the value of `access_token`.

### Logging out (no button in the UI)

Open the browser DevTools console on the app and run:

```js
localStorage.clear(); location.reload();
```

This wipes stored tokens and returns you to the login screen.

### Cleaning broken / partial cached tracks

Partial downloads (from interrupted streams or crashes) are cleaned up automatically on container startup. To also fix DB rows that still say "cached" when the file is missing or was deleted:

```bash
curl -X POST https://api.e-music.win/api/v1/system/repair-stale-tracks \
  -H "Authorization: Bearer <your_jwt_token>"
```

Requires admin role (see above). Returns a summary:

```json
{
  "message": "Repair complete",
  "deleted_stale_cache_index_rows": 0,
  "cleared_missing_file_refs": 5,
  "cleared_orphan_cache_flags": 2
}
```