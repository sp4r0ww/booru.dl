# booru.dl — Electron App Setup

## Requirements
- Node.js 18+
- Python 3.8+ with `pip install flask requests`

## Run in development
```bash
npm install
npm start
```

## Build installer

**Windows (.exe installer):**
```bash
npm run build:win
```

**Linux (AppImage):**
```bash
npm run build:linux
```

**macOS (dmg):**
```bash
npm run build:mac
```

Output goes to `dist/`.

## File structure
```
├── main.js        ← Electron main process
├── preload.js     ← Secure IPC bridge
├── package.json   ← Electron config + build settings
├── server.py      ← Python backend (spawned by Electron)
├── index.html     ← UI
├── app.js         ← Frontend JS
├── style.css      ← Styles
└── icon.png       ← App icon (add your own)
```

## Notes
- The app spawns `server.py` automatically on startup
- If Python is not found, a dialog will prompt you to install it
- Downloads still go to the folder you specify in the UI
- When running as web app (`python server.py`), the custom titlebar is hidden automatically
