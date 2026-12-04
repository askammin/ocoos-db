const {contextBridge, ipcRenderer} = require('electron');

contextBridge.exposeInMainWorld('ocoos', Object.freeze({
  ready: () => ipcRenderer.invoke('ocoos-ready'),
  state: state => ipcRenderer.invoke('ocoos-state', state),
  run: request => ipcRenderer.invoke('ocoos-run', request),
  cancel: id => ipcRenderer.invoke('ocoos-cancel', id),
  open: kind => ipcRenderer.invoke('ocoos-open', kind),
  save: request => ipcRenderer.invoke('ocoos-save-dialog', request),
  writeFlow: request => ipcRenderer.invoke('ocoos-write-flow', request),
  readFlow: file => ipcRenderer.invoke('ocoos-read-flow', file),
  reveal: file => ipcRenderer.invoke('ocoos-reveal', file),
  confirm: request => ipcRenderer.invoke('ocoos-confirm', request)
}));
