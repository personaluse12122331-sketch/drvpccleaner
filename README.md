# DRV - PC Cleaner

A modern, dark-designed web-based PC cleaner with a **Python (Flask) backend**,
**SQLite database**, and **Google OAuth login**. Includes **10 SafeCleaning
features** that avoid lagging and conflicts by moving items to a `backups/`
folder before removal.

## Project Structure
```
DRV-PC-Cleaner/
├── app.py                 # Flask backend + cleaning logic + OAuth
├── requirements.txt       # Python dependencies
├── .env.example           # Copy to .env and add your Google OAuth keys
├── README.md
├── instance/
│   └── drv_cleaner.db     # SQLite database (users + cleaning logs)
├── backups/               # Items are moved here before deletion (safety)
├── static/
│   ├── css/style.css      # Modern dark design (glassmorphism)
│   └── js/main.js         # Frontend API logic
└── templates/
    ├── base.html
    ├── login.html         # Google OAuth login page
    └── dashboard.html     # Main dashboard with 10 cleaning features
```

## 1. Install Dependencies
```powershell
cd 'D:\VILLARAMA LIAM ANDREI B - 11 ICT 2 ST JAMES\DRV-PC-Cleaner'
pip install -r requirements.txt
```

## 2. Configure Google OAuth
1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create a project > **APIs & Services > OAuth consent screen** (set your email, publish).
3. **Credentials > Create credentials > OAuth client ID** > Application type: **Web application**.
4. Add Authorized redirect URI: `http://127.0.0.1:5000/auth/callback`.
5. Copy the **Client ID** and **Client Secret**.

Create a `.env` file from the example:
```powershell
copy .env.example .env
```
Then edit `.env` and paste your credentials:
```
SECRET_KEY=any-random-secret-string
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
FLASK_PORT=5000
FLASK_DEBUG=1
```

> ⚠️ Until you add real Google credentials, the login page will show a
> "Google OAuth is not configured" error.

## 3. Run the App
```powershell
python app.py
```
Open your browser to: **http://127.0.0.1:5000**

## 4. How It Works
- **Login**: Click "Login with Google". On successful login, the user is
  automatically saved to the SQLite database (`users` table). Returning logins
  update `last_login`.
- **Dashboard**: 10 SafeCleaning feature cards. Click **Scan** to see what can
  be cleaned, then **Clean** to remove items (moved to `backups/` first).
- **History**: Every cleaning operation is logged to `cleaning_logs` with the
  user, feature, items cleaned, MB freed, status, and timestamp.
- **Daily use**: SQLite WAL mode keeps the database durable for daily use.

## 5. The 10 SafeCleaning Features
1. Temporary Files — clears user temp folders
2. Browser Cache — Chrome, Edge, Firefox cache
3. Recycle Bin / Trash — empties recycle bin
4. Windows Prefetch — clears `.pf` files
5. DNS Cache Flush — `ipconfig /flushdns`
6. Memory Optimizer — garbage collection + tiny temp cleanup
7. Startup Manager — lists/disables startup registry entries
8. Duplicate Finder — finds duplicate files by MD5 hash
9. Large Files Scanner — locates files over 100 MB
10. System Logs — cleans logs older than 7 days

## Safety
All removals go through `safe_remove()`, which moves items into the `backups/`
folder before permanent deletion, so nothing is lost immediately. System-critical
files are skipped automatically.
