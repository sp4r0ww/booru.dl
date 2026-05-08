const { ipcRenderer } = require('electron');

window.electron = {
  minimize:    () => ipcRenderer.invoke('window-minimize'),
  maximize:    () => ipcRenderer.invoke('window-maximize'),
  close:       () => ipcRenderer.invoke('window-close'),
  isMaximized: () => ipcRenderer.invoke('window-is-maximized'),
  pickFolder:  () => ipcRenderer.invoke('pick-folder'),
  onPyLog:     (cb) => ipcRenderer.on('py-log', (_, msg) => cb(msg)),
};
