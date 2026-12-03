const standalone = matchMedia('(display-mode: standalone)');
const isAppleMobile = /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const hasInstallHelp = isAppleMobile || /Android/i.test(navigator.userAgent);
let installPrompt;
let installing = false;
let installed = false;

function updateInstallControls() {
  document.documentElement.classList.toggle(
    'can-install-app',
    import.meta.env.PROD && window.isSecureContext && !installed &&
      !standalone.matches && !navigator.standalone && Boolean(installPrompt || hasInstallHelp),
  );
}

window.addEventListener('beforeinstallprompt', event => {
  if (!import.meta.env.PROD) return;
  event.preventDefault();
  installPrompt = event;
  updateInstallControls();
});
window.addEventListener('appinstalled', () => {
  installed = true;
  installPrompt = null;
  updateInstallControls();
});
standalone.addEventListener('change', updateInstallControls);
updateInstallControls();

const installHelp = document.createElement('dialog');
installHelp.className = 'install-help';
installHelp.setAttribute('aria-labelledby', 'install-help-title');
installHelp.innerHTML = `
  <h2 id="install-help-title">Install Aarohan Attendance</h2>
  <p>${isAppleMobile ? 'Open the Share menu and choose Add to Home Screen.' :
    'Open your browser menu and choose Install app or Add to Home screen.'}</p>
  <form method="dialog"><button class="button button-primary">Done</button></form>
`;
document.body.append(installHelp);

document.addEventListener('click', async event => {
  if (!event.target.closest('[data-install-app]') || installing) return;
  if (installPrompt) {
    const prompt = installPrompt;
    installPrompt = null;
    installing = true;
    try {
      const { outcome } = await prompt.prompt();
      if (outcome === 'accepted') installed = true;
    } catch {
      installHelp.showModal();
    } finally {
      installing = false;
      updateInstallControls();
    }
  } else {
    installHelp.showModal();
  }
});

const connectionStatus = document.createElement('div');
connectionStatus.className = 'connection-status';
connectionStatus.setAttribute('role', 'status');
connectionStatus.textContent = 'You’re offline. Reconnect to use attendance.';
document.body.prepend(connectionStatus);
function updateConnectionStatus() {
  connectionStatus.hidden = navigator.onLine;
}
window.addEventListener('online', updateConnectionStatus);
window.addEventListener('offline', updateConnectionStatus);
updateConnectionStatus();

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(error => {
    console.warn('Attendance offline screen could not be enabled.', error);
  });
}
