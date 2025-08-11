# LexIntel — Single GitHub Repo (v17)

This is a single repo containing both **backend (FastAPI)** and **frontend (Vite + React)** plus **Docker**, **Compose**, and **CI**.

## 1) Put this on GitHub (no CLI)
1. Download this zip.
2. Create a new empty GitHub repo (e.g., `lexintel-mvp`).
3. Click **Add file → Upload files**, drag‑drop the **unzipped folder contents**.
4. Commit. Done.

(If you prefer CLI: run the commands at the bottom.)

## 2) Run locally (one command)
```bash
docker compose up --build
# Frontend: http://localhost:3000
# API:      http://localhost:8000/healthz
```

## 3) Deploy backend (easiest)
- **Render**: This repo includes `render.yaml` — import your repo on Render and it will deploy the Docker backend.
- **Railway**: Includes `railway.json` for a one‑click Docker deploy.

After deploy, set the **frontend** env var:
- `VITE_API_BASE = https://<your-backend-host>`

## 4) Deploy frontend on Lovable
- In Lovable → **New Project → Import from GitHub** or **Upload code** (use `/frontend`).
- Build: `npm install && npm run build`
- Output: `dist`
- Env: `VITE_API_BASE = https://<your-backend-host>`
- Deploy.

## 5) Local Dev (separate)
**API**
```bash
cd backend/ingestion
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export CORS_ALLOW_ORIGINS=http://localhost:3000
export JWT_SECRET="change-me"
uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```
**Web**
```bash
cd frontend
npm install
npm run dev
```

## 6) Security & Settings
- Change `JWT_SECRET` in production.
- Set `CORS_ALLOW_ORIGINS` to your Lovable domain.
- Replace in‑memory DB with Postgres + S3 before real usage.

---

### Optional: Git CLI steps
```bash
git init
git remote add origin https://github.com/YOUR_USER/YOUR_REPO.git
git add .
git commit -m "LexIntel single-repo v17"
git push -u origin main
```
