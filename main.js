const { app, BrowserWindow, ipcMain, dialog, shell } = require('electron');
const { spawn } = require('child_process');
const path = require('path');
const http = require('http');
const fs   = require('fs');

let mainWindow = null;
let pyProcess  = null;
const PORT     = 5000;

function killExistingServer() {
  if (process.platform === 'win32') {
    try {
      require('child_process').execSync('taskkill /F /IM server.exe /T 2>nul', { stdio: 'ignore' });
    } catch (e) { }
  }
}
function startPython() {
  const serverExe = app.isPackaged
    ? path.join(process.resourcesPath, 'server.exe')
    : path.join(__dirname, 'backend', 'dist', 'server.exe');

  console.log('Launching backend from:', serverExe);
  killExistingServer();

  if (!fs.existsSync(serverExe)) {
    dialog.showErrorBox(
      'Backend Not Found',
      `server.exe not found at:\n${serverExe}\n\nRun "npm run build:py" to compile the backend first.`
    );
    app.quit();
    return;
  }

  pyProcess = spawn(serverExe, [], {
    stdio: ['ignore', 'pipe', 'pipe'],
    cwd: path.dirname(serverExe),
  });

  pyProcess.stdout.on('data', d => {
    const line = d.toString().trim();
    if (line) {
      console.log('[py]', line);
      if (mainWindow) mainWindow.webContents.send('py-log', line);
    }
  });

  pyProcess.stderr.on('data', d => {
    console.error('[py-err]', d.toString().trim());
  });

  pyProcess.on('error', err => {
    dialog.showErrorBox('Backend Failed', `Could not start server.exe.\nTrace: ${err.message}`);
    app.quit();
  });

  pyProcess.on('exit', code => {
    if (!app.isQuitting) {
      dialog.showErrorBox('Server Stopped', `Backend exited with code ${code}`);
      app.quit();
    }
  });
}

function waitForServer(retries = 40) {
  return new Promise((resolve, reject) => {
    function check(n) {
      http.get(`http://localhost:${PORT}/`, res => {
        if (res.statusCode < 500) resolve();
        else if (n > 0) setTimeout(() => check(n - 1), 500);
        else reject(new Error('Server not ready'));
      }).on('error', () => {
        if (n > 0) setTimeout(() => check(n - 1), 500);
        else reject(new Error('Server not ready'));
      });
    }
    check(retries);
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width:     1280,
    height:    800,
    minWidth:  900,
    minHeight: 600,
    frame:     false,
    backgroundColor: '#04050a',
    titleBarStyle:   'hidden',
    webPreferences: {
      preload:          path.join(__dirname, 'preload.js'),
      contextIsolation: false,
      nodeIntegration:  true,
      webSecurity:      false,
    },
    icon: path.join(__dirname, 'icon.ico'),
  });

  mainWindow.loadFile(path.join(__dirname, 'index.html'));
  mainWindow.on('closed', () => { mainWindow = null; });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
}

ipcMain.handle('window-minimize',    () => mainWindow?.minimize());
ipcMain.handle('window-maximize',    () => {
  if (mainWindow?.isMaximized()) mainWindow.unmaximize();
  else mainWindow?.maximize();
});
ipcMain.handle('window-close',       () => mainWindow?.close());
ipcMain.handle('window-is-maximized',() => mainWindow?.isMaximized() ?? false);
ipcMain.handle('pick-folder', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory', 'createDirectory'],
  });
  return result.canceled ? null : result.filePaths[0];
});

app.whenReady().then(async () => {
  startPython();

  try {
    await waitForServer();
  } catch {
    dialog.showErrorBox(
      'Could not connect to backend',
      'server.exe started but did not respond in time.\nCheck that port 5000 is free.'
    );
    app.quit();
    return;
  }

  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', () => { app.isQuitting = true; });

app.on('window-all-closed', () => {
  if (pyProcess) { pyProcess.kill(); pyProcess = null; }
  killExistingServer();
  if (process.platform !== 'darwin') app.quit();
});