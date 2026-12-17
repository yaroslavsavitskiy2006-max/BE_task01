const {app, BrowserWindow, shell, session} = require('electron');
const url = process.argv.find(arg => /^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(arg));
if (!url) {
  console.error('Запустите приложение через launch.py');
  process.exit(1);
}
let window;
app.setName('Парус');
app.whenReady().then(async () => {
  session.defaultSession.setPermissionRequestHandler((contents, permission, callback) => callback(false));
  window = new BrowserWindow({
    title: 'Парус', width: 1060, height: 750, minWidth: 410, minHeight: 610,
    backgroundColor: '#f0f5ff', autoHideMenuBar: true,
    webPreferences: {sandbox: true, contextIsolation: true, nodeIntegration: false}
  });
  window.removeMenu();
  window.webContents.setWindowOpenHandler(({url: target}) => {
    if (/^https:\/\/t\.me\/[a-zA-Z0-9_]+\?start=login$/.test(target)) {
      shell.openExternal(target);
    }
    return {action:'deny'};
  });
  window.webContents.on('will-navigate', (event, target) => {
    if (target !== url) event.preventDefault();
  });
  await window.loadURL(url);
}).catch(() => app.exit(1));
app.on('window-all-closed', () => app.quit());
