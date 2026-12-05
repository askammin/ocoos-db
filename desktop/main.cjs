const {app, BrowserWindow, Menu, dialog, ipcMain, session, shell} = require('electron');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

app.setName('Ocoos DB');
if (process.env.OCOOS_DB_USER_DATA) app.setPath('userData', process.env.OCOOS_DB_USER_DATA);
const packaged = app.isPackaged;
const local = path.resolve(__dirname, '..');
const resource = packaged ? process.resourcesPath : local;
const runtime = path.join(resource, 'runtime');
const engines = packaged ? path.join(runtime, 'engine') : path.join(local, 'ocoos-db', 'scripts');
const executable = packaged
  ? path.join(runtime, 'python', process.platform === 'win32' ? 'python.exe' : 'bin/python3.12')
  : (process.env.OCOOS_DB_PYTHON || (process.platform === 'darwin' ? '/opt/homebrew/bin/python3.12' : 'python3.12'));
const renderer = path.join(__dirname, 'index.html');
const children = new Map();
const allowedOperations = new Set([
  'capabilities', 'analyze-local', 'detect', 'tables', 'describe', 'query', 'profile', 'explain', 'format',
  'export', 'transfer', 'schema-compare', 'compare', 'workflow', 'backup', 'restore', 'admin', 'maintenance', 'open-document', 'health', 'edit'
]);
let mainWindow;

function credentialFreeSource(source) {
  if (!source || typeof source !== 'object' || source.jdbc) return null;
  const {password, ...portable} = source;
  return portable;
}

function cleanState(input) {
  const sources = Array.isArray(input.sources) ? input.sources.slice(0, 50).map(item => ({
    id: String(item.id), label: String(item.label), source: credentialFreeSource(item.source)
  })).filter(item => item.source) : [];
  const saved = Array.isArray(input.saved) ? input.saved.slice(0, 100).map(item => ({
    name: String(item.name), sql: String(item.sql), source: credentialFreeSource(item.source)
  })) : [];
  const history = Array.isArray(input.history) ? input.history.slice(0, 100).map(item => ({
    time: String(item.time), label: String(item.label), sql: String(item.sql)
  })) : [];
  return {sources, saved, history};
}

function loadState() {
  try {
    return cleanState(JSON.parse(fs.readFileSync(path.join(app.getPath('userData'), 'workspace.json'), 'utf8')));
  } catch {
    return cleanState({});
  }
}

let saveQueue = Promise.resolve();
function saveState(input) {
  const sanitized = cleanState(input);
  saveQueue = saveQueue.catch(() => {}).then(async () => {
    const folder = app.getPath('userData');
    const destination = path.join(folder, 'workspace.json');
    const temporary = path.join(folder, 'workspace.new.json');
    await fsp.mkdir(folder, {recursive: true});
    await fsp.writeFile(temporary, JSON.stringify(sanitized), {mode: 0o600});
    await fsp.rename(temporary, destination);
  });
  return saveQueue;
}

function pythonEnvironment() {
  const env = {...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8'};
  delete env.PYTHONPATH;
  delete env.PYTHONHOME;
  delete env.OCOOS_DB_DEBUG;
  if (packaged) {
    env.OCOOS_DB_PACKAGES = path.join(runtime, 'packages');
    env.OCOOS_DB_DRIVERS = path.join(runtime, 'drivers');
    env.JAVA_HOME = path.join(runtime, 'jre');
  }
  return env;
}

function runEngine(request) {
  const {id, action, args} = request;
  if (!allowedOperations.has(action) || typeof id !== 'string') {
    return Promise.reject(new Error('Unknown database operation.'));
  }
  return new Promise((resolve, reject) => {
    const env = pythonEnvironment();
    let analysisTemp;
    if (action === 'analyze-local') {
      analysisTemp = fs.mkdtempSync(path.join(app.getPath('temp'), 'ocoos-db-'));
      env.OCOOS_DB_ANALYSIS_TEMP = analysisTemp;
    }
    const worker = spawn(executable, ['-s', '-B', path.join(engines, 'ocoos_db.py'), 'rpc'], {
      cwd: app.getPath('userData'), windowsHide: true, env,
      stdio: ['pipe', 'pipe', 'pipe']
    });
    children.set(id, worker);
    const response = [];
    let bytes = 0;
    let oversized = false;
    worker.stdout.on('data', data => {
      bytes += data.length;
      if (bytes > 64 * 1024 * 1024) {
        oversized = true;
        worker.kill();
      } else {
        response.push(data);
      }
    });
    worker.stderr.resume();
    worker.on('error', error => {
      children.delete(id);
      reject(new Error('The bundled data engine could not start. ' + error.message));
    });
    worker.on('close', async (code, signal) => {
      children.delete(id);
      if (analysisTemp) {
        await fsp.rm(analysisTemp, {recursive: true, force: true, maxRetries: 3}).catch(error => {
          console.error('Could not remove analysis scratch files:', error.message);
        });
      }
      if (oversized) return reject(new Error('The preview is too large. Reduce the row limit or export directly.'));
      if (signal) return reject(new Error('Operation stopped. Check a transfer destination before retrying.'));
      try {
        const body = JSON.parse(Buffer.concat(response).toString('utf8'));
        if (!body.ok) return reject(new Error(body.error));
        resolve(body.data);
      } catch {
        reject(new Error('The data engine exited before returning a result (exit ' + code + ').'));
      }
    });
    worker.stdin.on('error', () => {});
    worker.stdin.end(JSON.stringify({action, args}));
  });
}

function allowedSender(event) {
  if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame !== event.sender.mainFrame
      || event.senderFrame.url !== pathToFileURL(renderer).href) {
    throw new Error('The action must come from the Ocoos DB desktop workspace.');
  }
}

function handle(name, fn) {
  ipcMain.handle(name, (event, value) => {
    allowedSender(event);
    return fn(value);
  });
}

async function preparedDemo() {
  const destination = path.join(app.getPath('userData'), 'Ocoos Demo.sqlite');
  const source = path.join(resource, packaged ? 'runtime' : 'desktop', 'demo.sqlite');
  await fsp.mkdir(path.dirname(destination), {recursive: true});
  try {
    await fsp.copyFile(source, destination, fs.constants.COPYFILE_EXCL);
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  return destination;
}

app.whenReady().then(() => {
  session.defaultSession.setPermissionRequestHandler((_web, _permission, reply) => reply(false));
  session.defaultSession.webRequest.onBeforeRequest({urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*']},
    (_details, reply) => reply({cancel: true}));
  const standard = [
    {label: 'Ocoos DB', submenu: [{role: 'about'}, {type: 'separator'}, {role: 'quit'}]},
    {label: 'Edit', submenu: [{role: 'undo'}, {role: 'redo'}, {type: 'separator'}, {role: 'cut'},
      {role: 'copy'}, {role: 'paste'}, {role: 'selectAll'}]},
    {label: 'View', submenu: [{role: 'resetZoom'}, {role: 'zoomIn'}, {role: 'zoomOut'}, {role: 'togglefullscreen'}]}
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(standard));
  const sourceFilter = {name: 'Databases and datasets', extensions: [
    'sqlite', 'sqlite3', 'db', 'duckdb', 'ddb', 'mdb', 'accdb', 'csv', 'tsv', 'json', 'jsonl',
    'ndjson', 'parquet', 'xlsx', 'xls', 'xlsb', 'xlsm', 'ods', 'dbf', 'pdf', 'xml', 'txt', 'prn'
  ]};
  handle('ocoos-ready', async () => ({demoPath: await preparedDemo(), state: loadState(), platform: process.platform}));
  handle('ocoos-state', saveState);
  handle('ocoos-run', runEngine);
  handle('ocoos-cancel', id => children.get(id)?.kill() || false);
  handle('ocoos-open', async kind => {
    const jar = kind === 'jar';
    const directory = kind === 'directory';
    const singleFilter = kind === 'recipe' ? [{name: 'Ocoos workflow', extensions: ['json']}] :
      kind === 'backup' ? [{name: 'Native backups', extensions: ['sqlite','sqlite3','db','duckdb','ddb','zip','dump','sql','backup']}, {name: 'All files', extensions: ['*']}] :
      jar ? [{name: 'JDBC libraries', extensions: ['jar']}] : [sourceFilter, {name: 'All files', extensions: ['*']}];
    const result = await dialog.showOpenDialog(mainWindow,
      {title: directory ? 'Choose the database client directory' : jar ? 'Choose JDBC libraries' : 'Open a file',
       properties: directory ? ['openDirectory'] : ['openFile', ...(jar ? ['multiSelections'] : [])],
       ...(directory ? {} : {filters:singleFilter})});
    return result.canceled ? null : (jar ? result.filePaths : result.filePaths[0]);
  });
  handle('ocoos-save-dialog', async ({title, file, ext}) => {
    const result = await dialog.showSaveDialog(mainWindow, {
      title, defaultPath: path.join(app.getPath('documents'), path.basename(file)),
      filters: [{name: ext.toUpperCase() + ' file', extensions: [ext]}]
    });
    return result.canceled ? null : result.filePath;
  });
  handle('ocoos-write-flow', async ({file, recipe}) => {
    const inputs = recipe.inputs.map(item => ({...item, source: credentialFreeSource(item.source)}));
    if (inputs.some(item => !item.source)) throw new Error('Custom JDBC credentials belong in environment-backed connection profiles.');
    await fsp.writeFile(file, JSON.stringify({...recipe, inputs}, null, 2) + '\n', {flag: 'wx', mode: 0o600});
    return file;
  });
  handle('ocoos-read-flow', async file => {
    const stat = await fsp.stat(file);
    if (stat.size > 1024 * 1024) throw new Error('The selected workflow is larger than 1 MB.');
    return JSON.parse(await fsp.readFile(file, 'utf8'));
  });
  handle('ocoos-reveal', file => shell.showItemInFolder(file));
  handle('ocoos-confirm', async ({message, detail, button}) => {
    const result = await dialog.showMessageBox(mainWindow, {type: 'question', message, detail,
      buttons: ['Cancel', button], cancelId: 0, defaultId: 0, noLink: true});
    return result.response === 1;
  });

  function createWindow() {
    mainWindow = new BrowserWindow({
      width: 1480, height: 940, minWidth: 880, minHeight: 610, title: 'Ocoos DB',
      backgroundColor: '#151321', show: false, autoHideMenuBar: true,
      icon: path.join(__dirname, 'assets', 'beaver.png'),
      webPreferences: {preload: path.join(__dirname, 'preload.cjs'), sandbox: true,
        contextIsolation: true, nodeIntegration: false, spellcheck: false}
    });
    mainWindow.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
    mainWindow.webContents.on('will-navigate', event => event.preventDefault());
    mainWindow.once('ready-to-show', () => mainWindow.show());
    mainWindow.loadFile(renderer);
  }
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
app.on('before-quit', () => {
  for (const child of children.values()) child.kill();
});
