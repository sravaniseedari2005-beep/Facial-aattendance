import './styles.css';
import { api, ApiError } from './api.js';
import './mobile.js';

const TIME_ZONE = 'Asia/Kolkata';
const MODEL_PATH = '/models';
const CONSENT_VERSION = 'aarohan-face-consent-v1';
const neonService = (import.meta.env.VITE_NEON_SERVICE_URL || '').replace(/\/+$/, '');
let brandLogo = '/aarohan-logo.png';
let calendarEvents;

const emptyData = () => ({ participants: [], records: [], studentRegistrationRequests: [], leaveRequests: [], calendar: [] });
let data = emptyData();
let activeView = 'Overview';
let currentUser = null;
let currentRole = null;
let studentProfile = null;
let gateMessage = '';
let loading = false;
let stream = null;
let modelsReady = false;
let modelsPromise = null;
let faceapi = null;
let cameraContext = null;
let lastWindowOpen = null;
let lastWindowEnded = null;
let lastDayKey = null;
let lastDataRefresh = 0;
let refreshingWorkspace = false;
const requestedPortal = new URLSearchParams(location.search).get('portal');
let loginPortal = requestedPortal === 'teacher' ? 'teacher' : 'student';
let selectedMonth = '';
let selectedAttendanceDate = '';
const navigationIcons = { Overview: '⌂', Attendance: '◷', Participants: '♙', Requests: '✉', Calendar: '▦', 'My leave': '✉', 'Monthly record': '▦' };

async function attendanceAction(action, values = {}) {
  return api.action(action, values);
}

function portalForRole(role) {
  return role === 'student' ? 'student' : 'teacher';
}

async function loadWorkspace() {
  if (!api.isConfigured()) {
    currentUser = null;
    currentRole = null;
    studentProfile = null;
    renderGate('Connect your backend', 'Set VITE_API_BASE_URL in .env.local to the address of your Python API.');
    return;
  }
  if (!api.hasSession()) {
    stopCalendarEvents();
    currentUser = null;
    currentRole = null;
    studentProfile = null;
    data = emptyData();
    loading = false;
    try {
      const { setupRequired } = await api.setupStatus();
      if (setupRequired) renderFirstAdminSetup();
      else renderLogin();
    } catch (error) {
      renderGate('Could not reach the backend', error.message || 'Start the local API and try again.');
    }
    return;
  }
  loading = true;
  renderGate('Loading your workspace', 'Connecting securely to Aarohan attendance…');
  try {
    currentUser = await api.currentUser();
  } catch (error) {
    loading = false;
    if (error instanceof ApiError && error.status === 401) {
      currentUser = null;
      currentRole = null;
      renderLogin('Your sign-in has expired. Please sign in again.');
    } else {
      renderGate('Could not verify sign-in', error.message || 'Check your connection and try again.');
    }
    return;
  }

  const sessionPortal = portalForRole(currentUser.role);
  if ((requestedPortal === 'student' || requestedPortal === 'teacher') && loginPortal !== sessionPortal) {
    await signOut();
    return;
  }
  loginPortal = sessionPortal;
  if (currentRole !== currentUser.role) activeView = currentUser.role === 'admin' ? 'Overview' : 'Attendance';
  currentRole = currentUser.role;
  try {
    if (currentRole === 'admin') {
      data = await fetchAdminData();
    } else if (currentRole === 'student') {
      const workspace = await api.studentWorkspace();
      studentProfile = workspace.participant;
      data = {
        participants: [workspace.participant],
        records: workspace.records,
        studentRegistrationRequests: [],
        leaveRequests: workspace.leaveRequests || [],
        calendar: workspace.calendar || [],
      };
    } else {
      data = emptyData();
      studentProfile = null;
    }
    lastDataRefresh = Date.now();
    gateMessage = '';
  } catch (error) {
    data = emptyData();
    gateMessage = error.message || 'Could not load attendance data.';
  }
  loading = false;
  render();
  if (['admin', 'student'].includes(currentRole)) startCalendarEvents();
}

function startCalendarEvents() {
  if (!neonService || calendarEvents || !window.EventSource) return;
  calendarEvents = new EventSource(`${neonService}/calendar-events`);
  calendarEvents.addEventListener('calendar', () => {
    if (!document.querySelector('#modal-root')?.childElementCount) refreshSharedData();
  });
}

function stopCalendarEvents() {
  calendarEvents?.close();
  calendarEvents = undefined;
}

async function fetchAdminData() {
  return api.workspace();
}

async function refreshSharedData() {
  if (!['admin', 'student'].includes(currentRole) || loading || refreshingWorkspace) return;
  const user = currentUser;
  const canApply = () => currentUser === user && !loading && !document.querySelector('#modal-root')?.childElementCount;
  if (!canApply()) return;
  refreshingWorkspace = true;
  try {
    const updated = currentRole === 'admin'
      ? await fetchAdminData()
      : await api.studentWorkspace().then(workspace => ({
          participants: [workspace.participant],
          records: workspace.records,
          studentRegistrationRequests: [],
          leaveRequests: workspace.leaveRequests || [],
          calendar: workspace.calendar || [],
        }));
    if (!canApply()) return;
    if (currentRole === 'student') studentProfile = updated.participants[0];
    lastDataRefresh = Date.now();
    const recovered = Boolean(gateMessage);
    gateMessage = '';
    if (recovered || sessionTimeChanged() || JSON.stringify(updated) !== JSON.stringify(data)) {
      data = updated;
      render();
    }
  } catch (error) {
    if (!canApply()) return;
    gateMessage = error.message || 'Could not refresh shared attendance data.';
    render();
  } finally {
    refreshingWorkspace = false;
  }
}

function renderGate(title, message) {
  document.querySelector('#app').innerHTML = `
    <main class="auth-shell"><section class="auth-card">
      <a class="brand-mark auth-brand" href="#" aria-label="Aarohan home"><img class="brand-logo" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt=""></a>
      <p class="eyebrow">ITDA PADERU · AAROHAN AI TRAINING GROUP</p>
      <h1>${escapeHtml(title)}<span class="heading-dot">.</span></h1>
      <p class="lede">${escapeHtml(message)}</p>
      ${loading ? '<span class="auth-spinner" aria-label="Loading"></span>' : '<button class="button button-outline" data-action="reload">Try again</button>'}
    </section></main>`;
  document.querySelector('[data-action="reload"]')?.addEventListener('click', () => location.reload());
}

function renderLogin(message = '', success = false, email = '') {
  const isStudentLogin = loginPortal === 'student';
  document.querySelector('#app').innerHTML = `
    <main class="auth-shell"><div class="sign-in-layout">
    <figure class="sign-in-photo${isStudentLogin ? '' : ' teacher-sign-in-photo'}"><img
      src="${isStudentLogin ? '/phone-attendance-sign-in.webp' : '/teacher-reviewing-attendance.webp'}"
      alt="${isStudentLogin ? 'A trainee holding a phone at eye level for attendance.' : 'A teacher checking student attendance against a classroom roster.'}"
      loading="lazy" decoding="async"></figure>
    <section class="auth-card">
      <a class="brand-mark auth-brand" href="#" aria-label="Aarohan home"><img class="brand-logo" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt=""></a>
      <p class="eyebrow">ITDA PADERU · AAROHAN AI TRAINING GROUP</p>
      <div class="login-portals" aria-label="Choose your portal">
        <button type="button" data-portal="student" aria-pressed="${loginPortal === 'student'}">Student</button>
        <button type="button" data-portal="teacher" aria-pressed="${loginPortal === 'teacher'}">Teacher</button>
      </div>
      <h1>${loginPortal === 'student' ? 'Student sign-in' : 'Teacher sign-in'}</h1>
      ${message ? `<div class="auth-message${success ? ' auth-success' : ''}" role="${success ? 'status' : 'alert'}">${escapeHtml(message)}</div>` : ''}
      <form id="login-form" class="auth-form">
        <label class="field-label" for="login-email">Email</label><input id="login-email" class="field-input" type="email" name="email" autocomplete="username" value="${escapeHtml(email)}" required />
        <label class="field-label" for="login-password">Password</label><input id="login-password" class="field-input" type="password" name="password" autocomplete="current-password" required />
        <button class="button button-primary full-width" type="submit">Sign in <span>↗</span></button>
      </form>
      <p class="auth-footnote"><button class="auth-link" type="button" data-action="forgot-password">Forgot password?</button></p>
      ${loginPortal === 'student' ? '<p class="auth-footnote">New student? <button class="auth-link" type="button" data-action="student-register">Create your account</button></p>' : ''}
      <button class="button button-secondary install-app" type="button" data-install-app>Install app</button>
    </section></div></main>`;
  document.querySelector('#login-form').addEventListener('submit', signIn);
  document.querySelector('[data-action="forgot-password"]').addEventListener('click', () => {
    renderPasswordReset('', document.querySelector('#login-email').value);
  });
  document.querySelector('[data-action="student-register"]')?.addEventListener('click', () => renderStudentRegistration());
  document.querySelectorAll('[data-portal]').forEach(button => button.addEventListener('click', () => {
    loginPortal = button.dataset.portal;
    renderLogin();
    document.querySelector(`[data-portal="${loginPortal}"]`).focus();
  }));
}

function renderPasswordReset(token = '', email = '') {
  const title = token ? 'Choose a new password' : 'Reset your password';
  document.querySelector('#app').innerHTML = `
    <main class="auth-shell"><section class="auth-card">
      <img class="brand-logo auth-brand" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt="Aarohan">
      <h1>${title}</h1>
      <p class="lede">${token ? 'Use at least 12 characters.' : 'Enter the email you registered with. We’ll send a link to choose a new password.'}</p>
      <form id="password-reset-form" class="auth-form">
        ${token ? `
          <label class="field-label" for="reset-password">New password</label><input class="field-input" id="reset-password" name="password" type="password" autocomplete="new-password" minlength="12" maxlength="128" required>
          <label class="field-label" for="reset-confirm">Confirm new password</label><input class="field-input" id="reset-confirm" name="confirm" type="password" autocomplete="new-password" minlength="12" maxlength="128" required>
        ` : `<label class="field-label" for="reset-email">Email</label><input class="field-input" id="reset-email" name="email" type="email" autocomplete="email" value="${escapeHtml(email)}" required>`}
        <button class="button button-primary full-width" type="submit">${token ? 'Save new password' : 'Send reset link'}</button>
        <p id="reset-feedback" role="status" class="auth-message" hidden></p>
      </form>
      ${token ? '<p class="auth-footnote"><button class="auth-link" type="button" id="retry-reset">Request a new link</button></p>' : ''}
      <p class="auth-footnote"><button class="auth-link" type="button" id="reset-back">Back to sign in</button></p>
    </section></main>`;
  document.querySelector('#reset-back').addEventListener('click', () => renderLogin());
  document.querySelector('#retry-reset')?.addEventListener('click', () => renderPasswordReset());
  const form = document.querySelector('#password-reset-form');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const fields = new FormData(form);
    const feedback = form.querySelector('#reset-feedback');
    const submit = form.querySelector('button[type="submit"]');
    feedback.hidden = true;
    feedback.classList.remove('auth-success');
    submit.disabled = true;
    try {
      if (token) {
        if (fields.get('password') !== fields.get('confirm')) throw new Error('The passwords must match.');
        await api.completePasswordReset(token, fields.get('password'));
        api.clearSession();
        if (form.isConnected) renderLogin('Your password was updated. Sign in with your new password.', true);
      } else {
        const result = await api.requestPasswordReset(fields.get('email'));
        feedback.textContent = result.message;
        feedback.classList.add('auth-success');
        feedback.hidden = false;
      }
    } catch (error) {
      feedback.textContent = error.message;
      feedback.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
}

function renderStudentRegistration(message = '') {
  document.querySelector('#app').innerHTML = `
    <main class="auth-shell"><section class="auth-card">
      <a class="brand-mark auth-brand" href="#" aria-label="Aarohan home"><img class="brand-logo" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt=""></a>
      <p class="eyebrow">STUDENT ACCESS · ITDA PADERU</p>
      <h1>Create your student account</h1>
      <p class="lede">Use your coaching student ID. You can sign in as soon as your account is created.</p>
      ${message ? `<div class="auth-message" role="alert">${escapeHtml(message)}</div>` : ''}
      <form id="student-registration-form" class="auth-form">
        <label class="field-label" for="student-name">Full name</label><input id="student-name" class="field-input" name="name" autocomplete="name" maxlength="80" required />
        <label class="field-label" for="student-code">Student ID</label><input id="student-code" class="field-input" name="participantCode" maxlength="40" required />
        <label class="field-label" for="student-email">Email</label><input id="student-email" class="field-input" type="email" name="email" autocomplete="email" maxlength="254" required />
        <label class="field-label" for="student-password">Create password</label><input id="student-password" class="field-input" type="password" name="password" autocomplete="new-password" minlength="12" maxlength="128" required />
        <p class="field-help">Use at least 12 characters. After creating your account, set up face check-in before marking attendance.</p>
        <button class="button button-primary full-width" type="submit">Create account</button>
      </form>
      <p class="auth-footnote">Already registered? <button class="auth-link" type="button" data-action="back-to-login">Sign in</button></p>
    </section></main>`;
  document.querySelector('#student-registration-form').addEventListener('submit', submitStudentRegistration);
  document.querySelector('[data-action="back-to-login"]').addEventListener('click', () => renderLogin());
}

async function submitStudentRegistration(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const values = new FormData(form);
  const email = String(values.get('email')).trim();
  const password = String(values.get('password'));
  button.disabled = true;
  button.textContent = 'Creating account…';
  try {
    await api.registerStudent({
      name: String(values.get('name')).trim(),
      participantCode: String(values.get('participantCode')).trim(),
      email,
      password,
    });
  } catch (error) {
    renderStudentRegistration(error.message || 'Could not create your account. Please check your details and try again.');
    return;
  }
  try {
    const result = await api.signIn(email, password);
    api.saveSession(result.accessToken);
    await loadWorkspace();
    if (currentRole === 'student' && studentProfile && !studentProfile.faceEnrolled) openStudentFaceEnrollment();
  } catch {
    renderLogin('Your account was created. Sign in to finish face setup.', true);
  }
}

function renderFirstAdminSetup(message = '') {
  document.querySelector('#app').innerHTML = `
    <main class="auth-shell"><section class="auth-card">
      <a class="brand-mark auth-brand" href="#" aria-label="Aarohan home"><img class="brand-logo" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt=""></a>
      <p class="eyebrow">LOCAL DEVELOPMENT MODE</p>
      <h1>Create admin<span class="heading-dot">.</span></h1>
      <p class="lede">Create the first administrator for this computer’s local demo database. This setup is available only until the first account is created.</p>
      ${message ? `<div class="auth-message" role="alert">${escapeHtml(message)}</div>` : ''}
      <form id="first-admin-form" class="auth-form">
        <label class="field-label" for="first-admin-email">Administrator email</label><input id="first-admin-email" class="field-input" type="email" name="email" autocomplete="username" required />
        <label class="field-label" for="first-admin-password">Password</label><input id="first-admin-password" class="field-input" type="password" name="password" autocomplete="new-password" minlength="12" maxlength="128" required />
        <label class="field-label" for="first-admin-confirm">Confirm password</label><input id="first-admin-confirm" class="field-input" type="password" name="confirmPassword" autocomplete="new-password" minlength="12" maxlength="128" required />
        <button class="button button-primary full-width" type="submit">Create local administrator <span>↗</span></button>
      </form>
      <p class="auth-footnote">Local demo only · data stays on this computer · not shared with other devices.</p>
    </section></main>`;
  document.querySelector('#first-admin-form').addEventListener('submit', createFirstAdmin);
}

async function createFirstAdmin(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const values = new FormData(form);
  const email = String(values.get('email')).trim();
  const password = String(values.get('password'));
  if (password !== String(values.get('confirmPassword'))) {
    renderFirstAdminSetup('The passwords do not match.');
    return;
  }
  button.disabled = true;
  button.textContent = 'Creating secure account…';
  try {
    const result = await api.setupFirstAdmin(email, password);
    api.saveSession(result.accessToken);
    await loadWorkspace();
  } catch (error) {
    renderFirstAdminSetup(error.message || 'Could not create the local administrator.');
  }
}

window.addEventListener('aarohan:session-expired', () => {
  stopCalendarEvents();
  stopCamera();
  currentUser = null;
  currentRole = null;
  studentProfile = null;
  data = emptyData();
  renderLogin('Your sign-in has expired. Please sign in again.');
});

async function signIn(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const values = new FormData(form);
  const email = String(values.get('email')).trim();
  const selectedPortal = loginPortal;
  button.disabled = true;
  button.textContent = 'Signing in…';
  try {
    const result = await api.signIn(
      email,
      String(values.get('password')),
    );
    if (!form.isConnected) return;
    const accountPortal = portalForRole(result.user.role);
    if (accountPortal !== selectedPortal) {
      renderLogin(`This account uses the ${accountPortal === 'student' ? 'Student' : 'Teacher'} portal. Select that tab to sign in.`, false, email);
      return;
    }
    api.saveSession(result.accessToken);
    await loadWorkspace();
  } catch (error) {
    if (!form.isConnected) return;
    renderLogin(error instanceof ApiError && error.status === 401
      ? 'The email or password did not match. Check whether Chrome filled an older password and try again.'
      : 'Could not complete sign-in. Please try again.', false, email);
    return;
  }
}

async function signOut() {
  stopCalendarEvents();
  stopCamera();
  api.clearSession();
  currentUser = null;
  currentRole = null;
  studentProfile = null;
  data = emptyData();
  activeView = 'Overview';
  selectedMonth = '';
  selectedAttendanceDate = '';
  renderLogin();
}

function indiaParts(date = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(date);
  return Object.fromEntries(parts.filter(part => part.type !== 'literal').map(part => [part.type, part.value]));
}

function todayKey() {
  const p = indiaParts();
  return `${p.year}-${p.month}-${p.day}`;
}

function attendanceWindowOpen(date = new Date()) {
  const p = indiaParts(date);
  const seconds = Number(p.hour) * 3600 + Number(p.minute) * 60 + Number(p.second);
  return seconds >= 13 * 3600 + 30 * 60 && seconds < 16 * 3600 + 60;
}

function attendanceWindowEnded() {
  const { hour, minute } = indiaParts();
  return Number(hour) * 60 + Number(minute) >= 961;
}

function trainingDay(day, override = (data.calendar || []).find(item => item.day === day)) {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  return override || { kind: weekday === 0 || weekday === 6 ? 'weekend' : 'working', label: '' };
}

function approvedLeaveOn(day) {
  return data.leaveRequests.some(item => item.status === 'approved' && item.startDate <= day && item.endDate >= day);
}

function checkInLocation(context, button) {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('Location requires HTTPS or localhost and a supported browser.'));
      return;
    }
    let best;
    let watch;
    const timer = window.setTimeout(() => finish(), 20_000);
    function finish(error) {
      navigator.geolocation.clearWatch(watch);
      window.clearTimeout(timer);
      delete context.cancelLocation;
      if (error) reject(error);
      else if (best || cameraContext !== context) resolve(best);
      else reject(new Error('Could not get a location reading. Enable device location and try again near a window or outdoors.'));
    }
    context.cancelLocation = () => finish();
    watch = navigator.geolocation.watchPosition(({ coords: { latitude, longitude, accuracy } }) => {
      if (cameraContext !== context) return finish();
      if (!best || accuracy < best.accuracy) best = { latitude, longitude, accuracy };
      if (best.accuracy <= 25) return finish();
      button.textContent = `Improving location (±${Math.ceil(best.accuracy)} m)…`;
    }, error => {
      if (error.code === 1) finish(new Error('Allow precise location in your browser and device settings, then try again.'));
    }, { enableHighAccuracy: true, maximumAge: 0, timeout: 20_000 });
  });
}

function timeText(date = new Date()) {
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: TIME_ZONE, hour: 'numeric', minute: '2-digit', hour12: true,
  }).format(date);
}

function dateText(date = new Date()) {
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: TIME_ZONE, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  }).format(date);
}

function formatTime(value) {
  return new Intl.DateTimeFormat('en-IN', { timeZone: TIME_ZONE, hour: 'numeric', minute: '2-digit', hour12: true })
    .format(new Date(value));
}

function escapeHtml(value = '') {
  return String(value).replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function initials(name = '') {
  return name.trim().split(/\s+/).slice(0, 2).map(part => part[0] || '').join('').toUpperCase() || '•';
}

function attendanceRecords(day) {
  return data.records.filter(record => record.date === day).sort((a, b) => b.timestamp.localeCompare(a.timestamp));
}

function todayRecords() {
  return attendanceRecords(todayKey());
}

function attendeeNames(day = todayKey()) {
  const byId = new Map(data.participants.map(participant => [participant.id, participant]));
  return attendanceRecords(day).map(record => ({ ...record, participant: byId.get(record.participantId) }));
}

function notify(message, type = 'success') {
  const region = document.querySelector('#toast-region');
  if (!region) return;
  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  toast.textContent = message;
  region.append(toast);
  window.setTimeout(() => toast.remove(), 4000);
}

function render() {
  if (!currentRole) return renderLogin();
  const openCount = todayRecords().length;
  const isOpen = attendanceWindowOpen();
  lastWindowOpen = isOpen;
  lastWindowEnded = attendanceWindowEnded();
  lastDayKey = todayKey();
  const isAdmin = currentRole === 'admin';
  const isStudent = currentRole === 'student';
  const requestCount = (data.studentRegistrationRequests?.length || 0) + pendingLeave().length;
  const navigation = isAdmin
    ? ['Overview', 'Attendance', 'Participants', 'Requests', 'Calendar']
    : isStudent ? ['Attendance', 'My leave', 'Monthly record'] : ['Attendance'];
  document.querySelector('#app').innerHTML = `
    <aside class="rail">
      <a class="brand-mark" href="#" aria-label="Aarohan home"><img class="brand-logo" src="${escapeHtml(brandLogo)}" width="1347" height="1167" alt=""></a>
      <div class="rail-label">WORKSPACE</div>
      <nav class="side-nav" aria-label="Main navigation">
        ${navigation.map(name => `
          <button class="nav-link ${activeView === name ? 'active' : ''}" data-view="${name}" ${activeView === name ? 'aria-current="page"' : ''}>
            <span class="nav-icon" aria-hidden="true">${navigationIcons[name]}</span><span class="nav-label desktop-label">${name === 'Participants' ? 'Student roster' : name}</span><span class="nav-label mobile-label">${name === 'Participants' ? 'Roster' : name === 'Monthly record' ? 'Records' : name === 'My leave' ? 'Leave' : name}</span>
            ${name === 'Attendance' ? `<span class="nav-count">${openCount}</span>` : ''}
            ${name === 'Requests' && requestCount ? `<span class="nav-count">${requestCount}</span>` : ''}
          </button>`).join('')}
      </nav>
      <div class="rail-spacer"></div>
      <div class="rail-local-card"><span class="local-dot"></span><div><strong>Secure workspace</strong><small>Synced to your group</small></div></div>
      ${isAdmin ? `<button class="nav-link privacy-link ${activeView === 'Privacy' ? 'active' : ''}" data-view="Privacy"><span class="nav-icon">◇</span>Privacy & settings</button>` : ''}
      <div class="profile-mini"><span class="profile-avatar">${escapeHtml(initials(isStudent ? studentProfile?.name : currentUser?.email || 'A'))}</span><div><strong>${escapeHtml(isStudent ? studentProfile?.name || currentUser?.email : currentUser?.email || 'Signed in')}</strong><small>${isAdmin ? 'Teacher / administrator' : isStudent ? 'Student' : 'Kiosk'}</small></div><button class="signout-button" data-action="sign-out">Sign out</button></div>
      <details class="mobile-account">
        <summary>Account</summary>
        <div class="mobile-account-panel">
          <strong>${escapeHtml((isStudent && studentProfile?.name) || currentUser?.email || 'Signed in')}</strong>
          ${isAdmin ? '<button type="button" data-view="Privacy">Privacy & settings</button>' : ''}
          <button type="button" data-install-app>Install app</button>
          <button type="button" data-action="sign-out">Sign out</button>
        </div>
      </details>
    </aside>
    <main class="main">
      <header class="topbar"><div class="breadcrumb">Aarohan AI Training Group <span>/</span> <b>${escapeHtml(activeView)}</b></div><div class="top-actions"><span class="top-date">${escapeHtml(dateText())}</span><span class="top-divider"></span><span class="device-chip"><span class="local-dot"></span>Live shared records</span></div></header>
      <div class="content">
        ${gateMessage ? `<div class="sample-notice"><span>ⓘ</span><div><strong>Could not load live data</strong><p>${escapeHtml(gateMessage)}</p></div><button data-action="refresh">Retry</button></div>` : ''}
        ${currentRole === 'kiosk' ? kioskAttendanceView(isOpen) : ''}
        ${isStudent && activeView === 'Attendance' ? studentAttendanceView(isOpen) : ''}
        ${isStudent && activeView === 'My leave' ? studentLeaveView() : ''}
        ${isStudent && activeView === 'Monthly record' ? monthlyRecordView() : ''}
        ${isAdmin && activeView === 'Overview' ? overviewView(isOpen, openCount) : ''}
        ${isAdmin && activeView === 'Attendance' ? attendanceView(isOpen) : ''}
        ${isAdmin && activeView === 'Participants' ? participantsView() : ''}
        ${isAdmin && activeView === 'Requests' ? registrationRequestsView() + teacherLeaveView() : ''}
        ${isAdmin && activeView === 'Calendar' ? teacherCalendarView() : ''}
        ${isAdmin && activeView === 'Privacy' ? privacyView() : ''}
      </div>
    </main>
    <div id="toast-region" class="toast-region" aria-live="polite"></div>
    <div id="modal-root"></div>`;
  bindNavigation();
  bindViewActions();
  document.querySelectorAll('[data-capture-preview]').forEach(panel => {
    loadAttendanceCapture(panel, panel.dataset.capturePreview);
  });
  document.querySelector('#attendance-date')?.addEventListener('change', event => {
    selectedAttendanceDate = event.target.value;
    render();
    document.querySelector('#attendance-date').focus();
  });
  document.querySelector('#attendance-month')?.addEventListener('change', event => {
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(event.target.value)) return;
    selectedMonth = event.target.value;
    render();
    document.querySelector('#attendance-month').focus();
  });
}

function sessionTimeChanged() {
  return lastWindowOpen !== attendanceWindowOpen()
    || lastWindowEnded !== attendanceWindowEnded()
    || lastDayKey !== todayKey();
}

function refreshSessionStatus() {
  if (!currentRole) return;
  if (document.querySelector('#modal-root')?.childElementCount) return;
  if (sessionTimeChanged()) {
    if (currentRole === 'admin' || currentRole === 'student') refreshSharedData();
    else render();
  } else if ((currentRole === 'admin' || currentRole === 'student') && Date.now() - lastDataRefresh >= 10_000) {
    refreshSharedData();
  }
}

function pendingLeave() {
  return (data.leaveRequests || []).filter(item => item.status === 'pending');
}

function profileAvatar(person) {
  const photo = person?.profilePhoto;
  return `<span class="participant-avatar">${photo?.startsWith('data:image/jpeg;base64,')
    ? `<img src="${escapeHtml(photo)}" alt="" loading="lazy">`
    : escapeHtml(initials(person?.name || ''))}</span>`;
}

function unreportedAbsences(workspace, today, windowEnded) {
  const date = new Date(`${today}T00:00:00Z`);
  if (!windowEnded) date.setUTCDate(date.getUTCDate() - 1);
  const calendar = new Map((workspace.calendar || []).map(item => [item.day, item]));
  let day = date.toISOString().slice(0, 10);
  while (trainingDay(day, calendar.get(day) || null).kind !== 'working') {
    date.setUTCDate(date.getUTCDate() - 1);
    day = date.toISOString().slice(0, 10);
  }
  const cutoff = Date.parse(`${day}T16:01:00+05:30`);
  const checkedIn = new Set(workspace.records.filter(record => record.date === day).map(record => record.participantId));
  const reported = new Set((workspace.leaveRequests || [])
    .filter(request => request.startDate <= day && request.endDate >= day).map(request => request.participantId));
  const students = workspace.participants.filter(person => person.email && Date.parse(person.enrolledAt) < cutoff
    && !checkedIn.has(person.id) && !reported.has(person.id));
  return { day, students };
}

function absenceAlert() {
  const { day, students } = unreportedAbsences(data, todayKey(), attendanceWindowEnded());
  return `<section class="absence-alert" aria-labelledby="absence-alert-title">
    <div class="absence-alert-heading"><div><h2 id="absence-alert-title">Unreported absences</h2>
    <p>${escapeHtml(dateText(new Date(`${day}T12:00:00+05:30`)))} · Last completed class</p></div>
    <span class="absence-alert-count">${students.length} to follow up</span></div>
    ${students.length ? `<ul>${students.map(person => `<li><strong>${escapeHtml(person.name)}</strong><span>${escapeHtml(person.participantCode)}</span></li>`).join('')}</ul>`
      : '<p>No students missed check-in without a leave request.</p>'}
    </section>`;
}

function overviewView(isOpen, openCount) {
  const today = todayKey();
  const onLeave = new Set((data.leaveRequests || [])
    .filter(item => item.status === 'approved' && item.startDate <= today && item.endDate >= today)
    .map(item => item.participantId)).size;
  const registrations = data.studentRegistrationRequests?.length || 0;
  const pending = pendingLeave().length;
  const metrics = [
    ['Student strength', data.participants.length, 'Students on the roster', 'Participants', 'violet'],
    ['Checked in today', openCount, `Of ${data.participants.length} on the roster`, 'Attendance', 'teal'],
    ['On leave today', onLeave, 'Approved leave', 'Requests', 'blue'],
    ['Pending approvals', registrations + pending, `${registrations} registrations · ${pending} leave requests`, 'Requests', 'amber'],
  ];
  const entries = attendeeNames().slice(0, 5);
  return `
    <section class="welcome-row teacher-welcome">
      <div class="teacher-welcome-copy">
        <p class="teacher-welcome-date">${escapeHtml(dateText())}</p>
        <h1>Welcome, Teacher <span aria-hidden="true">🙏</span></h1>
        <p class="teacher-checkin-status"><strong>${isOpen ? 'Check-in open' : 'Check-in closed'}</strong><span>1:30–4:00 PM IST</span></p>
        <button class="button teacher-welcome-action" data-view="Attendance">Take attendance</button>
      </div>
      <img class="teacher-welcome-photo" src="/teacher-reviewing-attendance.webp" width="1020" height="680"
        alt="A teacher reviewing student attendance at a classroom desk." decoding="async">
    </section>
    <section class="dashboard-metrics teacher-metrics" aria-label="Daily overview">
      ${metrics.map(([label, count, detail, view, tone]) => `<button class="dashboard-metric metric-${tone}" data-view="${view}"><span>${label}</span><strong>${count}</strong><small>${detail}</small></button>`).join('')}
    </section>
    ${gateMessage ? '' : absenceAlert()}
    <section class="section-heading"><div><p class="eyebrow">THE DAILY ROLL</p><h2>Today’s attendance</h2></div><button class="text-button" data-view="Attendance">View full list <span>→</span></button></section>
    ${entries.length ? `<div class="table-wrap"><table><thead><tr><th>PARTICIPANT</th><th>PARTICIPANT ID</th><th>CHECK-IN TIME</th><th>METHOD</th><th>CAPTURE</th><th></th></tr></thead><tbody>${entries.map(entryRow).join('')}</tbody></table></div>` : emptyAttendance()}
    <section class="section-heading"><h2>Student profiles</h2><button class="text-button" data-view="Participants">View roster</button></section>
    ${data.participants.length ? `<div class="participant-grid">${data.participants.slice(0, 4).map(person => `<article class="participant-card dashboard-profile">${profileAvatar(person)}<div><h3>${escapeHtml(person.name)}</h3><p class="participant-code">${escapeHtml(person.participantCode)}</p><span>${person.faceEnrolled ? 'Face enrolled' : 'Face not enrolled'}</span></div></article>`).join('')}</div>` : '<p class="dashboard-empty">Approved students will appear here.</p>'}`;
}

function attendanceView(isOpen) {
  const day = selectedAttendanceDate || todayKey();
  const rows = attendeeNames(day);
  const checkedIn = new Set(todayRecords().map(record => record.participantId));
  const remaining = data.participants.filter(person => !checkedIn.has(person.id));
  return `
    <section class="page-heading"><div><p class="eyebrow">SESSION CHECK-IN</p><h1>Attendance<span class="heading-dot">.</span></h1><p class="lede">${escapeHtml(dateText())} <span class="heading-separator">·</span> 1:30–4:00 PM IST</p></div><button class="button button-outline" data-action="export"><span>↓</span> Export CSV</button></section>
    <div class="session-banner ${isOpen ? 'session-open' : ''}"><span class="status-pip ${isOpen ? 'pip-open' : ''}"></span><div><strong>${isOpen ? 'Check-in is open' : 'Check-in is currently closed'}</strong><p>${isOpen ? 'Participants can check in through the 4:00 PM minute, India time.' : 'The 1:30–4:00 PM Asia/Kolkata window includes the full 4:00 minute (through 4:00:59 PM). The device clock is used.'}</p></div><span class="session-clock">${escapeHtml(timeText())} <small>IST</small></span></div>
    <div class="attendance-layout">
      <section class="scan-card"><div class="scan-card-head"><div><p class="eyebrow">SECURE FACE MATCHING</p><h2>Quick check-in</h2></div><span class="privacy-pill"><span class="local-dot"></span>Encrypted templates</span></div>
        <div class="camera-stage" id="camera-stage"><div class="camera-placeholder"><div class="camera-glyph">⌾</div><strong>Camera preview</strong><span>Successful face check-ins save one encrypted attendance photo.</span><button class="button button-primary button-small" data-action="camera-attendance">Enable camera</button></div></div>
        <div class="camera-disclaimer"><span>ⓘ</span><p>Face scanning is the standard check-in method. Face matching is approximate and has no liveness detection.</p></div>
        <div class="scan-actions"><button class="button button-primary" data-action="scan" ${!isOpen ? 'disabled' : ''}>Open camera check-in <span>↗</span></button><span class="scan-hint">Camera access starts only when you choose it.</span></div>
      </section>
      <section class="manual-card"><div class="manual-heading"><span class="manual-icon">✓</span><div><p class="eyebrow">STAFF ASSISTED</p><h2>Urgent manual check-in</h2></div></div><p class="manual-copy">Use only when an urgent issue prevents a face scan. Confirm the student in person first.</p>
        <label class="field-label" for="manual-person">Select participant</label><select class="field-input" id="manual-person"><option value="">Choose a participant…</option>${remaining.map(person => `<option value="${escapeHtml(person.id)}">${escapeHtml(person.name)} · ${escapeHtml(person.participantCode)}</option>`).join('')}</select>
        <button class="button button-dark full-width" data-action="manual-checkin" ${!isOpen || !remaining.length ? 'disabled' : ''}>Confirm check-in <span>↗</span></button>
        ${!isOpen ? '<p class="field-help">Available only during the attendance window.</p>' : ''}
      </section>
    </div>
    <section class="section-heading attendance-list-head"><div><p class="eyebrow">${rows.length} CHECKED IN</p><h2>Attendance list</h2></div><label class="month-control">Attendance date<input id="attendance-date" class="field-input" type="date" max="${todayKey()}" value="${escapeHtml(day)}"></label></section>
    ${rows.length ? `<div class="table-wrap"><table><thead><tr><th>PARTICIPANT</th><th>PARTICIPANT ID</th><th>CHECK-IN TIME</th><th>METHOD</th><th>CAPTURE</th><th></th></tr></thead><tbody>${rows.map(entryRow).join('')}</tbody></table></div>` : '<p class="dashboard-empty">No check-ins recorded for this date.</p>'}`;
}

function studentAttendanceView(isOpen) {
  if (!studentProfile) return '';
  const faceEnrolled = studentProfile.faceEnrolled;
  const today = todayKey();
  const day = trainingDay(today);
  const onLeave = approvedLeaveOn(today);
  const canCheckIn = faceEnrolled && isOpen && day.kind === 'working' && !onLeave;
  const dayLabel = day.label || ({ working: 'Working day', weekend: 'Weekend · no class', holiday: 'Public holiday' })[day.kind];
  const nextScheduleChange = data.calendar.find(entry => entry.day > today);
  const todayEntry = todayRecords().find(record => record.participantId === studentProfile?.id);
  const latestCapture = data.records
    .filter(record => record.participantId === studentProfile?.id && record.hasCapture)
    .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp))[0];
  const history = data.records.slice(0, 12);
  return `
    <section class="welcome-row student-welcome">
      <div><p class="eyebrow">STUDENT PORTAL · ${escapeHtml(studentProfile?.participantCode || '')}</p><h1>Hello, ${escapeHtml(studentProfile?.name?.split(/\s+/)[0] || 'student')}<span class="heading-dot">.</span> <span class="student-wave" aria-hidden="true">👋</span></h1><p class="lede">Your attendance and training session, all in one place.</p></div>
    </section>
    <section class="hero-panel student-hero-panel">
      <div class="hero-copy"><div class="hero-kicker"><span class="status-pip ${canCheckIn ? 'pip-open' : ''}"></span>${escapeHtml(dayLabel)}</div><h2>${escapeHtml(dateText())}</h2>${day.kind === 'working' ? '<p>Check in at <strong>ITDA Paderu</strong> from <strong>1:30–4:00 PM IST</strong>.</p>' : '<p>No attendance is due today.</p>'}</div>
    </section>
    <div class="session-banner ${todayEntry ? 'session-open' : ''}"><span class="status-pip ${todayEntry || canCheckIn ? 'pip-open' : ''}"></span><div><strong>${todayEntry ? 'You are marked present today' : onLeave ? 'Your leave is approved for today' : day.kind !== 'working' ? 'No class today' : !faceEnrolled ? 'Face registration required for self check-in' : canCheckIn ? 'Check-in is open' : 'Check-in is closed'}</strong><p>${todayEntry ? `Recorded at ${escapeHtml(formatTime(todayEntry.timestamp))} IST.` : onLeave ? 'You can view the decision in My leave.' : day.kind !== 'working' ? escapeHtml(dayLabel) : 'Student check-in uses your camera and precise device location.'}</p></div><span class="session-clock">${escapeHtml(timeText())} <small>IST</small></span></div>
    ${nextScheduleChange ? `<div class="session-banner"><div><strong>Upcoming ${nextScheduleChange.kind === 'holiday' ? 'public holiday' : 'working day'}</strong><p>${escapeHtml(nextScheduleChange.label)} · ${escapeHtml(dateText(new Date(`${nextScheduleChange.day}T12:00:00+05:30`)))}</p></div></div>` : ''}
    <div class="student-checkin-grid">
      <section class="scan-card student-checkin-card"><div class="scan-card-head"><h2>Face check-in</h2><span class="privacy-pill"><span class="local-dot"></span>${faceEnrolled ? 'Face profile ready' : 'Setup required'}</span></div>
        ${todayEntry ? studentCheckInSummary(todayEntry) : `<p class="student-checkin-copy">${faceEnrolled ? 'Look at the camera to check in. Your scan is matched only to your own profile.' : 'Register your face before marking attendance yourself. You can share the same capture as your profile photo.'}</p>`}
        ${!todayEntry?.hasCapture && latestCapture ? studentCheckInSummary(latestCapture, false) : ''}
        ${faceEnrolled && !todayEntry && !latestCapture ? '<p class="student-checkin-copy">Your attendance photo will appear here after your first successful face check-in.</p>' : ''}
        <div class="student-checkin-actions">
          ${!faceEnrolled ? '<button class="button button-primary" data-action="student-face-enroll">Set up face check-in</button>'
            : todayEntry ? '' : `<button class="button button-primary" data-action="student-camera" ${!canCheckIn ? 'disabled' : ''}>Scan face to check in</button>`}
          ${faceEnrolled ? '<button class="text-button student-remove-face" data-action="student-remove-face">Remove my face profile</button>' : ''}
        </div>
        <div class="camera-disclaimer"><span>ⓘ</span><p>Face matching is approximate and has no liveness detection. Face scanning is the standard check-in method.</p></div>
      </section>
      <aside class="student-help-card"><div class="manual-icon">✓</div><p class="eyebrow">NEED HELP?</p><h3>Help with face scanning</h3><p>Check your camera permissions and try better lighting. If you still cannot scan and it is urgent, ask your teacher for manual check-in.</p><span class="student-id-chip">${escapeHtml(studentProfile?.participantCode || '')}</span></aside>
    </div>
    <div class="student-checkin-grid dashboard-student-tools">
      <section class="manual-card"><div class="manual-heading">${profileAvatar(studentProfile)}<h2>Profile photo</h2></div><p>Share a face photo with your teacher. It will appear next to your name on the teacher dashboard.</p><div class="request-actions"><button class="button button-primary" data-action="capture-profile-photo">Take face photo</button><button class="button button-outline" data-action="student-photo">Upload photo</button>${studentProfile?.profilePhoto ? '<button class="button button-outline" data-action="remove-photo">Remove photo</button>' : ''}</div></section>
      <section class="manual-card"><div class="manual-heading"><h2>Your training records</h2></div><div class="request-actions"><button class="button button-outline" data-view="Monthly record">Monthly attendance</button><button class="button button-outline" data-view="My leave">My leave requests</button></div></section>
    </div>
    <section class="section-heading attendance-list-head"><div><p class="eyebrow">YOUR TRAINING RECORD</p><h2>Recent attendance</h2></div><span class="date-badge">${history.length} ${history.length === 1 ? 'record' : 'records'}</span></section>
    ${history.length ? `<div class="table-wrap"><table><thead><tr><th>DATE</th><th>CHECK-IN TIME</th><th>METHOD</th><th>STATUS</th><th>CAPTURE</th></tr></thead><tbody>${history.map(record => `<tr><td>${escapeHtml(new Intl.DateTimeFormat('en-IN', { timeZone: TIME_ZONE, day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(`${record.date}T12:00:00+05:30`)))}</td><td>${escapeHtml(formatTime(record.timestamp))} IST</td><td><span class="method-pill">${record.method === 'face' ? 'Face matched' : 'Staff assisted'}</span></td><td><span class="check-time"><span class="check-dot"></span>Present</span></td><td>${captureButton(record)}</td></tr>`).join('')}</tbody></table></div>` : `<div class="empty-state"><div class="empty-orbit"><span>◷</span></div><h3>No attendance records yet</h3><p>Your teacher will see each check-in as soon as it is recorded.</p></div>`}`;
}

function leaveList(requests, teacher) {
  if (!requests.length) return '<p class="dashboard-empty">No leave requests yet.</p>';
  return `<div class="registration-request-list leave-list">${requests.map(item => `
    <article class="registration-request-card">
      <div class="request-details"><h3>${escapeHtml(teacher ? item.participantName : item.leaveType)}</h3>
      <p>${teacher ? `${escapeHtml(item.participantCode)} · ${escapeHtml(item.leaveType)} · ` : ''}${escapeHtml(item.startDate)} to ${escapeHtml(item.endDate)}</p>
      ${item.note ? `<p>${escapeHtml(item.note)}</p>` : ''}
      <span class="leave-status leave-${escapeHtml(item.status)}">${escapeHtml(item.status)}</span></div>
      <div class="request-actions"><button class="button button-outline button-small" data-action="leave-letter" data-id="${escapeHtml(item.id)}">View letter</button>${teacher && item.status === 'pending' ? `<button class="button button-primary button-small" data-action="approve-leave" data-id="${escapeHtml(item.id)}">Approve</button><button class="button button-outline button-small" data-action="decline-leave" data-id="${escapeHtml(item.id)}">Decline</button>` : ''}</div>
    </article>`).join('')}</div>`;
}

function studentLeaveView() {
  return `<section class="page-heading"><div><h1>My leave</h1><p class="lede">Send a reason and check your teacher’s decision here.</p></div>
    <button class="button button-primary" data-action="request-leave">Request leave</button></section>${leaveList(data.leaveRequests, false)}`;
}

function monthlyRecordView() {
  const today = todayKey();
  const month = selectedMonth || today.slice(0, 7);
  const [year, number] = month.split('-').map(Number);
  const end = new Date(`${month}-28T00:00:00Z`);
  end.setUTCFullYear(year, number, 0);
  const endDay = `${month}-${end.getUTCDate()}`;
  const present = new Map(data.records.map(record => [record.date, record]));
  const overrides = new Map(data.calendar.map(item => [item.day, item]));
  const leaves = data.leaveRequests.filter(item => item.startDate <= endDay && item.endDate >= `${month}-01`);
  const closedToday = attendanceWindowEnded();
  const joinedDate = studentProfile?.joinedDate;
  const rows = Array.from({ length: end.getUTCDate() }, (_, index) => {
    const day = `${month}-${String(index + 1).padStart(2, '0')}`;
    const scheduled = trainingDay(day, overrides.get(day) || null);
    let status = 'Scheduled';
    if (present.has(day)) status = 'Present';
    else if (scheduled.kind === 'holiday') status = 'Public holiday';
    else if (scheduled.kind === 'weekend') status = 'Weekend';
    else if (!joinedDate || day < joinedDate) status = 'Before enrolment';
    else if (leaves.some(item => item.status === 'approved' && item.startDate <= day && item.endDate >= day)) status = 'Approved leave';
    else if (day < today || (day === today && closedToday)) status = 'Absent';
    return { day, status, label: scheduled.label, record: present.get(day) };
  });
  const count = status => rows.filter(row => row.status === status).length;
  const metrics = [['Present days', count('Present'), 'teal'], ['Absent days', count('Absent'), 'amber'],
    ['Approved leave days', count('Approved leave'), 'violet'], ['Leave requests', leaves.length, 'blue']];
  return `<section class="page-heading"><div><h1>Monthly attendance</h1><p class="lede">Your check-ins, absences and leave for the selected month.</p></div>
    <label class="month-control">Month<input id="attendance-month" class="field-input" type="month" value="${escapeHtml(month)}"></label></section>
    <section class="dashboard-metrics monthly-metrics">${metrics.map(([label, value, tone]) => `<div class="dashboard-metric metric-${tone}"><span>${label}</span><strong>${value}</strong></div>`).join('')}</section>
    <div class="table-wrap"><table><thead><tr><th>Date</th><th>Status</th><th>Class schedule</th><th>Capture</th></tr></thead><tbody>
    ${rows.map(row => `<tr><td>${escapeHtml(dateText(new Date(`${row.day}T12:00:00+05:30`)))}</td><td><span class="month-status">${escapeHtml(row.status)}</span></td><td>${escapeHtml(row.label || '—')}</td><td>${captureButton(row.record)}</td></tr>`).join('')}</tbody></table></div>`;
}

function teacherCalendarView() {
  const entries = data.calendar || [];
  return `<section class="page-heading"><div><h1>Training calendar</h1><p class="lede">Monday through Friday are working days. Add public holidays or open a weekend for a special class.</p></div>
    <button class="button button-primary" data-action="set-training-day">Add calendar date</button></section>
    ${entries.length ? `<div class="table-wrap"><table><thead><tr><th>Date</th><th>Schedule</th><th>Name</th><th>Action</th></tr></thead><tbody>
    ${entries.map(entry => `<tr><td>${escapeHtml(entry.day)}</td><td>${entry.kind === 'working' ? 'Working day' : 'Public holiday'}</td><td>${escapeHtml(entry.label)}</td><td><div class="calendar-actions"><button class="button button-outline button-small" data-action="set-training-day" data-id="${escapeHtml(entry.day)}">Edit</button><button class="button button-outline button-small" data-action="remove-training-day" data-id="${escapeHtml(entry.day)}">Remove</button></div></td></tr>`).join('')}</tbody></table></div>`
    : '<p class="dashboard-empty">No holidays or special class dates have been added.</p>'}`;
}

function registrationRequestsView() {
  const requests = data.studentRegistrationRequests || [];
  return `
    <section class="page-heading"><div><h1>Student requests</h1><p class="lede">Verify student registrations and review leave requests.</p></div><button class="button button-outline" data-action="refresh">Refresh list</button></section>
    <section class="section-heading"><h2>Registration approvals</h2></section>
    ${requests.length ? '<p class="lede">These requests were submitted before student self-registration was introduced.</p>' : ''}
    ${requests.length ? `<div class="registration-request-list">${requests.map(request => `<article class="registration-request-card"><div class="request-avatar">${escapeHtml(initials(request.name))}</div><div class="request-details"><h3>${escapeHtml(request.name)}</h3><p>${escapeHtml(request.participantCode)} <span>·</span> ${escapeHtml(request.email)}</p><small>Requested ${escapeHtml(new Intl.DateTimeFormat('en-IN', { timeZone: TIME_ZONE, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(request.createdAt)))}</small></div><div class="request-actions"><button class="button button-primary button-small" data-action="approve-registration" data-id="${escapeHtml(request.id)}">Approve</button><button class="button button-outline button-small" data-action="reject-registration" data-id="${escapeHtml(request.id)}">Decline</button></div></article>`).join('')}</div>` : '<p class="dashboard-empty">No registration approvals are pending. Students can create their own accounts.</p>'}`;
}

function teacherLeaveView() {
  return `<section class="section-heading"><h2>Leave requests</h2></section>${leaveList(data.leaveRequests || [], true)}`;
}

function kioskAttendanceView(isOpen) {
  return `
    <section class="page-heading"><div><p class="eyebrow">SECURE KIOSK CHECK-IN</p><h1>Attendance<span class="heading-dot">.</span></h1><p class="lede">${escapeHtml(dateText())} · 1:30–4:00 PM IST</p></div></section>
    <div class="session-banner ${isOpen ? 'session-open' : ''}"><span class="status-pip ${isOpen ? 'pip-open' : ''}"></span><div><strong>${isOpen ? 'Check-in is open' : 'Check-in is currently closed'}</strong><p>${isOpen ? 'Face matching is performed securely for this training group.' : 'The 1:30–4:00 PM Asia/Kolkata window includes the full 4:00 minute.'}</p></div><span class="session-clock">${escapeHtml(timeText())} <small>IST</small></span></div>
    <section class="scan-card kiosk-scan-card"><div class="scan-card-head"><div><p class="eyebrow">ON-DEVICE CAMERA · SECURE SERVER MATCH</p><h2>Quick check-in</h2></div><span class="privacy-pill"><span class="local-dot"></span>Encrypted templates</span></div>
      <div class="camera-stage" id="camera-stage"><div class="camera-placeholder"><div class="camera-glyph">⌾</div><strong>Camera preview</strong><span>Successful face check-ins save one encrypted attendance photo.</span><button class="button button-primary button-small" data-action="camera-attendance" ${!isOpen ? 'disabled' : ''}>Enable camera</button></div></div>
      <div class="camera-disclaimer"><span>ⓘ</span><p>Face matching is approximate, has no liveness detection, and is not proof of identity. Ask staff for help if matching fails.</p></div>
      <div class="scan-actions"><button class="button button-primary" data-action="scan" ${!isOpen ? 'disabled' : ''}>Open camera check-in <span>↗</span></button><span class="scan-hint">The scan is matched before the attendance photo is saved.</span></div>
    </section>`;
}

function studentCheckInSummary(record, isToday = true) {
  return `<div class="daily-checkin">
    ${record.hasCapture ? `<div class="daily-checkin-photo attendance-capture" data-capture-preview="${escapeHtml(record.id)}" role="status">Loading photo…</div>` : ''}
    <div class="daily-checkin-details">
      <strong class="daily-checkin-status">${isToday ? '✓ Present today' : 'Last saved check-in photo'}</strong>
      <p>${isToday ? '' : `${escapeHtml(dateText(new Date(record.timestamp)))} · `}${escapeHtml(formatTime(record.timestamp))} IST · ${record.method === 'face' ? 'Face matched' : 'Staff assisted'}</p>
      ${record.hasCapture ? captureButton(record) : '<p>No attendance photo was saved for this check-in.</p>'}
    </div>
  </div>`;
}

function captureButton(record) {
  return record?.hasCapture
    ? `<button class="button button-outline button-small" data-action="view-attendance-capture" data-id="${escapeHtml(record.id)}">View capture</button>`
    : record ? 'No capture' : '—';
}

async function openAttendanceCapture(id) {
  const record = data.records.find(item => item.id === id && item.hasCapture);
  if (!record) return;
  const person = data.participants.find(item => item.id === record.participantId) || studentProfile;
  openModal(`<div class="modal-head"><h2>Attendance capture</h2><button class="icon-button" data-close aria-label="Close">×</button></div>
    <p class="modal-intro">${escapeHtml(person?.name || '')} · ${escapeHtml(record.date)} · ${escapeHtml(formatTime(record.timestamp))} IST</p>
    <div class="attendance-capture" role="status">Loading photo…</div>`);
  await loadAttendanceCapture(document.querySelector('#modal-root .attendance-capture'), id);
}

async function loadAttendanceCapture(panel, id) {
  try {
    const { imageData } = await api.attendanceCapture(id);
    if (!panel.isConnected) return;
    if (!imageData?.startsWith('data:image/jpeg;base64,')) throw new Error('No photo is available.');
    const photo = document.createElement('img');
    photo.src = imageData;
    photo.alt = 'Face captured during this check-in';
    panel.replaceChildren(photo);
  } catch (error) {
    panel.textContent = error.message || 'Could not open this photo.';
  }
}

function entryRow(entry) {
  if (!entry.participant) return '';
  const capture = entry.hasCapture
    ? `<button type="button" class="teacher-capture-button" data-action="view-attendance-capture" data-id="${escapeHtml(entry.id)}" aria-label="View attendance photo for ${escapeHtml(entry.participant.name)}"><span class="teacher-capture-preview" data-capture-preview="${escapeHtml(entry.id)}">Loading…</span></button>`
    : 'No capture';
  return `<tr><td><div class="person-cell">${profileAvatar(entry.participant)}<span><strong>${escapeHtml(entry.participant.name)}</strong></span></div></td><td><span class="code-chip">${escapeHtml(entry.participant.participantCode)}</span></td><td><span class="check-time"><span class="check-dot"></span>${escapeHtml(formatTime(entry.timestamp))}</span></td><td><span class="method-pill">${entry.method === 'face' ? 'Face matched' : 'Staff assisted'}</span></td><td>${capture}</td><td><button class="icon-button danger-hover" title="Delete attendance record" aria-label="Delete attendance record" data-action="delete-record" data-id="${escapeHtml(entry.id)}">×</button></td></tr>`;
}

function emptyAttendance() {
  return `<div class="empty-state"><div class="empty-orbit"><span>◷</span></div><h3>No check-ins yet</h3><p>When a participant checks in, their name and time will appear here.</p></div>`;
}

function participantsView() {
  const cards = data.participants.map(person => `
    <article class="participant-card">
      <div class="participant-top">${profileAvatar(person)}<button class="icon-button danger-hover" title="Delete participant" aria-label="Delete ${escapeHtml(person.name)}" data-action="delete-person" data-id="${escapeHtml(person.id)}">×</button></div>
      <h3>${escapeHtml(person.name)}</h3><p class="participant-code">${escapeHtml(person.participantCode)}</p>
      ${person.email ? `<p class="student-email">${escapeHtml(person.email)}</p>` : ''}
      <div class="participant-meta"><span><span class="meta-dot"></span>${person.faceEnrolled ? 'Encrypted face template' : 'Face check-in not set up'}</span><span>${person.enrolledAt ? `Added ${escapeHtml(new Intl.DateTimeFormat('en-IN', { timeZone: TIME_ZONE, day: 'numeric', month: 'short' }).format(new Date(person.enrolledAt)))}` : ''}</span></div>
      <button class="delete-link" data-action="delete-person" data-id="${escapeHtml(person.id)}">Delete participant <span>↗</span></button>
    </article>`).join('');
  return `
    <section class="page-heading"><div><p class="eyebrow">SHARED TRAINING ROSTER</p><h1>Participants<span class="heading-dot">.</span></h1><p class="lede">Approved student accounts and teacher-added participants appear here. Face matching is optional.</p></div><button class="button button-primary" data-action="enroll"><span>＋</span> Enroll participant</button></section>
    <div class="privacy-banner"><span class="privacy-banner-icon">◇</span><p><strong>Consent comes first.</strong> Explicit consent is required before a face descriptor is encrypted and stored centrally. A face photo is saved with successful face check-ins for the student and authorized teachers.</p><button data-view="Privacy">More about data <span>→</span></button></div>
    <div class="participant-toolbar"><span>${data.participants.length} ${data.participants.length === 1 ? 'participant' : 'participants'}</span></div>
    ${data.participants.length ? `<div class="participant-grid">${cards}</div>` : `<div class="empty-state participant-empty"><div class="empty-orbit"><span>♙</span></div><h3>Your roster starts here</h3><p>Add a participant with their explicit consent. The roster syncs to your group.</p><button class="button button-primary button-small" data-action="enroll">Enroll participant <span>↗</span></button></div>`}`;
}

function privacyView() {
  return `
    <section class="page-heading"><div><p class="eyebrow">SECURE SHARED WORKSPACE</p><h1>Privacy & settings<span class="heading-dot">.</span></h1><p class="lede">Understand how participant and attendance data is handled.</p></div></section>
    <section class="privacy-lead"><div class="privacy-lock">◇</div><div><p class="eyebrow">ENCRYPTED · ACCESS CONTROLLED</p><h2>Training records sync securely.</h2><p>Participant names and attendance records are stored in PostgreSQL and shared with authorized administrators. Face descriptors are encrypted by the Python API with an application-held AES-GCM key and can only be decrypted by the API for matching. A successful face check-in also stores an encrypted, cropped photo with the attendance record. Only the student and authorized teachers can view it.</p></div></section>
    <section class="privacy-grid">
      <article class="privacy-item"><span class="privacy-number">01</span><h3>Only with consent</h3><p>Students create their own accounts and enroll their face before self check-in. Consent version and time are recorded. Students choose whether to share a profile photo.</p></article>
      <article class="privacy-item"><span class="privacy-number">02</span><h3>Encrypted templates</h3><p>Face templates and attendance photos are encrypted separately. The encryption key is held by the API.</p></article>
      <article class="privacy-item"><span class="privacy-number">03</span><h3>Not a security system</h3><p>Face matching is approximate, may fail, and has no liveness detection. It is not proof of identity; use staff confirmation when appropriate.</p></article>
      <article class="privacy-item"><span class="privacy-number">04</span><h3>Teacher-approved access</h3><p>Student sign-up creates a pending request, not an active account. A teacher must verify the student ID and approve access before sign-in.</p></article>
    </section>
    <section class="data-actions"><div><p class="eyebrow">YOUR DATA CONTROLS</p><h2>Delete what you don’t need.</h2><p>Removing a participant permanently deletes their encrypted face template and attendance records.</p></div><button class="button button-danger" data-action="clear-all">Delete all group data</button></section>
    <section class="privacy-footnote"><strong>Prototype, not official ITDA infrastructure.</strong><p>Obtain institutional approval and informed participant consent before using real biometric data. Face matching has no liveness detection and is not proof of identity. Attendance scans are processed in memory. Students can separately share an encrypted profile photo with their teacher and remove it from their profile.</p></section>`;
}

function bindNavigation() {
  document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', event => {
    event.preventDefault();
    stopCamera();
    activeView = button.dataset.view;
    render();
    window.scrollTo(0, 0);
    const heading = document.querySelector('.content h1');
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }));
}

function bindViewActions() {
  document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', () => handleAction(button.dataset.action, button.dataset.id)));
}

async function handleAction(action, id) {
  switch (action) {
    case 'enroll': openEnrollment(); break;
    case 'camera-attendance': openAttendanceCamera(); break;
    case 'scan': openAttendanceCamera(); break;
    case 'student-camera': openAttendanceCamera(); break;
    case 'student-face-enroll': openStudentFaceEnrollment(); break;
    case 'student-remove-face': await deleteOwnFaceProfile(); break;
    case 'student-photo': openStudentPhoto(); break;
    case 'view-attendance-capture': await openAttendanceCapture(id); break;
    case 'capture-profile-photo': openCaptureModal({ kind: 'profile-photo' }); break;
    case 'remove-photo': await updateStudentWorkspace(api.deleteStudentPhoto, 'Profile photo removed.'); break;
    case 'request-leave': openLeaveRequest(); break;
    case 'leave-letter': openLeaveLetter(id); break;
    case 'set-training-day': openTrainingDay(id); break;
    case 'remove-training-day': await updateStudentWorkspace(() => api.removeTrainingDay(id), 'Calendar date removed.'); break;
    case 'approve-leave': await updateStudentWorkspace(() => api.reviewLeaveRequest(id, 'approved'), 'Leave approved.'); break;
    case 'decline-leave': await updateStudentWorkspace(() => api.reviewLeaveRequest(id, 'declined'), 'Leave declined.'); break;
    case 'delete-person': await deleteParticipant(id); break;
    case 'delete-record': await deleteRecord(id); break;
    case 'clear-all': await clearAll(); break;
    case 'approve-registration': await reviewRegistration(id, true); break;
    case 'reject-registration': await reviewRegistration(id, false); break;
    case 'refresh': await loadWorkspace(); break;
    case 'manual-checkin': await manualCheckIn(); break;
    case 'sign-out': await signOut(); break;
    case 'export': exportCsv(); break;
  }
}

async function reviewRegistration(id, approve) {
  const request = data.studentRegistrationRequests?.find(item => item.id === id);
  if (!request) return;
  if (!approve && !window.confirm(`Decline the registration request from ${request.name}? This removes the request from the review list.`)) return;
  try {
    if (approve) await api.approveRegistration(id);
    else await api.rejectRegistration(id);
    await loadWorkspace();
    notify(approve ? `${request.name} was approved and can now sign in.` : 'Student request declined.');
  } catch (error) {
    notify(error.message || 'Could not update the registration request.', 'error');
  }
}

async function deleteOwnFaceProfile() {
  if (!studentProfile?.faceEnrolled || !window.confirm('Remove your encrypted face profile? Your attendance history will remain. Register your face again before your next check-in.')) return;
  try {
    await api.deleteStudentFace();
    await loadWorkspace();
    notify('Your face profile was removed.');
  } catch (error) {
    notify(error.message || 'Could not remove your face profile.', 'error');
  }
}

function openModal(content, onClose) {
  const root = document.querySelector('#modal-root');
  root.innerHTML = `<div class="modal-backdrop" role="presentation"><section class="modal" role="dialog" aria-modal="true">${content}</section></div>`;
  root.querySelectorAll('[data-close]').forEach(button => button.addEventListener('click', () => { stopCamera(); root.innerHTML = ''; onClose?.(); }));
  root.querySelector('.modal-backdrop').addEventListener('click', event => {
    if (event.target === event.currentTarget) { stopCamera(); root.innerHTML = ''; onClose?.(); }
  });
}

async function updateStudentWorkspace(action, message) {
  try {
    await action();
    await loadWorkspace();
    notify(message);
  } catch (error) {
    notify(error.message, 'error');
  }
}

function openWorkspaceForm(title, fields, submitLabel, submit, message, afterSave) {
  openModal(`<div class="modal-head"><h2>${title}</h2><button class="icon-button" data-close aria-label="Close">×</button></div>
    <form class="dashboard-form">${fields}<p role="alert" class="form-error"></p><button class="button button-primary" type="submit">${submitLabel}</button></form>`);
  const form = document.querySelector('.dashboard-form');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    const feedback = form.querySelector('[role="alert"]');
    feedback.textContent = '';
    button.disabled = true;
    try {
      const result = await submit(new FormData(form));
      await loadWorkspace();
      notify(message);
      afterSave?.(result);
    } catch (error) {
      feedback.textContent = error.message;
      button.disabled = false;
    }
  });
}

function openLeaveRequest() {
  const today = todayKey();
  openWorkspaceForm('Request leave', `
    <label>Leave type<select class="field-input" name="leaveType"><option>Sick leave</option><option>Personal leave</option><option>Family responsibility</option><option>Other</option></select></label>
    <label>Start date<input class="field-input" name="startDate" type="date" min="${today}" required></label>
    <label>End date<input class="field-input" name="endDate" type="date" min="${today}" required></label>
    <label>Reason for leave<textarea class="field-input" name="note" maxlength="500" rows="3" required></textarea></label>`,
  'Send request', fields => api.createLeaveRequest(Object.fromEntries(fields)), 'Leave request sent.', result => openLeaveLetter(result.id));
  const { startDate, endDate } = document.querySelector('.dashboard-form').elements;
  startDate.addEventListener('change', () => {
    endDate.min = startDate.value || today;
    if (!endDate.value || endDate.value < endDate.min) endDate.value = startDate.value;
  });
}

function openLeaveLetter(id) {
  const item = data.leaveRequests.find(request => request.id === id);
  if (!item) return;
  const name = item.participantName || studentProfile?.name;
  const code = item.participantCode || studentProfile?.participantCode;
  const formatDay = day => dateText(new Date(`${day}T12:00:00+05:30`));
  const period = item.startDate === item.endDate ? formatDay(item.startDate) : `${formatDay(item.startDate)} to ${formatDay(item.endDate)}`;
  openModal(`<div class="modal-head"><h2>Leave letter</h2><button class="icon-button" data-close aria-label="Close">×</button></div>
    <article class="leave-letter" id="leave-letter-preview">
      <header class="letter-masthead">
        <img src="/aarohan-logo.png" width="1347" height="1167" alt="">
        <div><strong>Aarohan AI Fellowship Program</strong><span>ITDA Paderu · Alluri Sitharama Raju District</span></div>
      </header>
      <div class="letter-envelope">
        <address><span>To</span><strong>The Training Coordinator</strong><br>Aarohan AI Fellowship Program<br>ITDA Paderu</address>
        ${item.createdAt ? `<p class="letter-date"><span>Submitted</span>${escapeHtml(dateText(new Date(item.createdAt)))}</p>` : ''}
      </div>
      <h3>Application for ${escapeHtml(item.leaveType.toLowerCase())}</h3>
      <div class="letter-period"><span>Requested leave</span><strong>${escapeHtml(period)}</strong></div>
      <div class="letter-body">
        <p>Dear Training Coordinator,</p>
        <p>I am writing to request leave for the period shown above.</p>
        ${item.note ? `<p class="letter-reason"><strong>Reason for leave</strong><br>${escapeHtml(item.note)}</p>` : ''}
        <p>Thank you for considering my request.</p>
        <p class="letter-signature">Sincerely,<br><strong>${escapeHtml(name || '')}</strong><br><span>Student ID ${escapeHtml(code || '')}</span></p>
      </div>
      <footer class="letter-decision"><span>Request status</span><strong class="leave-status leave-${escapeHtml(item.status)}">${escapeHtml(item.status)}</strong></footer>
    </article><div class="modal-actions letter-actions"><button type="button" class="button button-outline" id="toggle-letter-paper" aria-controls="leave-letter-preview" aria-pressed="false">Paper view</button><button type="button" class="button button-primary" id="print-leave-letter">Print or save as PDF</button></div>`);
  document.querySelector('#toggle-letter-paper').addEventListener('click', event => {
    const paperView = document.querySelector('#leave-letter-preview').classList.toggle('letter-paper');
    event.currentTarget.setAttribute('aria-pressed', String(paperView));
  });
  document.querySelector('#print-leave-letter').addEventListener('click', () => window.print());
}

function openTrainingDay(day) {
  const entry = (data.calendar || []).find(item => item.day === day);
  openWorkspaceForm(entry ? 'Edit calendar date' : 'Add calendar date', `
    <label>Date<input class="field-input" name="day" type="date" value="${escapeHtml(entry?.day || todayKey())}" ${entry ? 'readonly' : ''} required></label>
    <label>Schedule<select class="field-input" name="kind"><option value="holiday">Public holiday</option><option value="working" ${entry?.kind === 'working' ? 'selected' : ''}>Working day or special class</option></select></label>
    <label>Name<input class="field-input" name="label" maxlength="100" value="${escapeHtml(entry?.label || '')}" placeholder="Holiday or class name" required></label>`,
  'Save calendar date', fields => api.saveTrainingDay(Object.fromEntries(fields)), 'Calendar updated.');
}

function openStudentPhoto() {
  openWorkspaceForm('Profile photo', `
    <label>Choose a photo<input class="field-input" name="photo" type="file" accept="image/*" required></label>
    <label class="photo-consent"><input type="checkbox" required> I consent to storing this photo and sharing it with my teacher.</label>`,
  'Save photo', async fields => {
    const file = fields.get('photo');
    if (file.size > 10_000_000) throw new Error('Choose an image under 10 MB.');
    let image;
    try {
      image = await createImageBitmap(file);
    } catch {
      throw new Error('Choose a supported image, such as JPEG or PNG.');
    }
    try {
      await api.saveStudentPhoto(profileJpeg(image, image.width, image.height), CONSENT_VERSION);
    } finally {
      image.close();
    }
  }, 'Profile photo saved.');
}

function profileJpeg(source, width, height, face, maxSize = 160) {
  const canvas = document.createElement('canvas');
  const side = Math.min(width, height, face ? Math.max(face.width, face.height) * 1.65 : Infinity);
  const centerX = face ? face.x + face.width / 2 : width / 2;
  const centerY = face ? face.y + face.height / 2 : height / 2;
  const x = Math.max(0, Math.min(width - side, centerX - side / 2));
  const y = Math.max(0, Math.min(height - side, centerY - side / 2));
  canvas.width = canvas.height = Math.max(1, Math.min(maxSize, Math.floor(side)));
  const drawing = canvas.getContext('2d');
  drawing.imageSmoothingQuality = 'high';
  drawing.drawImage(source, x, y, side, side, 0, 0, canvas.width, canvas.height);
  for (const quality of [0.88, 0.78, 0.65, 0.5]) {
    const jpeg = canvas.toDataURL('image/jpeg', quality);
    if (jpeg.length <= 32_000) return jpeg;
  }
  if (maxSize > 160) return profileJpeg(source, width, height, face);
  throw new Error('The photo is too large to save. Try scanning again.');
}

function openEnrollment() {
  openModal(`
    <div class="modal-head"><div><p class="eyebrow">NEW ENROLLMENT</p><h2>Add participant</h2></div><button class="icon-button" data-close aria-label="Close">×</button></div>
    <form id="enroll-form" class="modal-form">
      <label class="field-label" for="enroll-name">Full name</label><input id="enroll-name" class="field-input" name="name" autocomplete="name" maxlength="80" placeholder="Participant name" required />
      <label class="field-label" for="enroll-code">Participant ID</label><input id="enroll-code" class="field-input" name="code" maxlength="40" placeholder="For example, AAR-024" required />
      <div class="consent-box"><span class="consent-symbol">✓</span><div><strong>Explicit consent required</strong><p>Tell the participant their encrypted mathematical face descriptor will be stored in the group’s cloud database for attendance matching. A photo is saved with each successful face check-in. They may request deletion at any time; provide a non-biometric attendance alternative.</p><label class="consent-check"><input id="consent-check" type="checkbox" required /><span>I have explained the central storage and the participant explicitly consents.</span></label></div></div>
      <div class="modal-actions"><button type="button" class="button button-outline" data-close>Cancel</button><button type="submit" class="button button-primary">Continue to camera <span>↗</span></button></div>
    </form>`);
  document.querySelector('#enroll-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!document.querySelector('#consent-check').checked) return;
    const formData = new FormData(event.currentTarget);
    const name = String(formData.get('name')).trim();
    const participantCode = String(formData.get('code')).trim();
    if (!name || !participantCode) return;
    if (data.participants.some(person => person.participantCode.toLowerCase() === participantCode.toLowerCase())) {
      notify('That participant ID is already in the shared roster.', 'error');
      return;
    }
    openCaptureModal({ kind: 'enroll', name, participantCode });
  });
}

function openAttendanceCamera() {
  if (!attendanceWindowOpen()) {
    notify('Check-in is available only from 1:30 to 4:00 PM Asia/Kolkata.', 'error');
    return;
  }
  if (currentRole === 'student') {
    if (!studentProfile?.faceEnrolled) {
      notify('Register your face before checking in.', 'error');
      return;
    }
    openCaptureModal({ kind: 'student-attendance' });
    return;
  }
  openCaptureModal({ kind: 'attendance' });
}

function openStudentFaceEnrollment() {
  openModal(`
    <div class="modal-head"><div><h2>Register your face</h2></div><button class="icon-button" data-close aria-label="Close">×</button></div>
    <p class="modal-intro">Set up face check-in for <strong>${escapeHtml(studentProfile.name)}</strong> · ${escapeHtml(studentProfile.participantCode)}. Your encrypted face template will be used to match future check-ins to this account.</p>
    <label class="consent-check student-consent-check"><input id="student-face-consent" type="checkbox" /><span>I understand and explicitly consent to storing my encrypted face descriptor for attendance.</span></label>
    <p class="modal-intro">Choose whether to save the same capture as your profile photo. If you share it, the photo will appear in your student profile and on your teacher’s dashboard.</p>
    <div class="modal-actions"><button type="button" class="button button-outline" data-close>Not now</button><button type="button" class="button button-outline" data-enrollment-photo="no">Continue without photo</button><button type="button" class="button button-primary" data-enrollment-photo="yes">Continue and share photo</button></div>`);
  document.querySelectorAll('[data-enrollment-photo]').forEach(button => button.addEventListener('click', () => {
    if (!document.querySelector('#student-face-consent').checked) {
      notify('Please check the consent box or choose Not now.', 'error');
      return;
    }
    openCaptureModal({
      kind: 'student-enroll', name: studentProfile.name, participantCode: studentProfile.participantCode,
      sharePhoto: button.dataset.enrollmentPhoto === 'yes',
    });
    startCamera();
  }));
}

function openCaptureModal(context) {
  cameraContext = context;
  const enrollment = context.kind === 'enroll' || context.kind === 'student-enroll';
  const photoOnly = context.kind === 'profile-photo';
  const title = photoOnly ? 'Take face photo' : enrollment ? 'Capture face descriptor' : 'Match participant';
  openModal(`
    <div class="modal-head"><h2>${title}</h2><button class="icon-button" data-close aria-label="Close">×</button></div>
    ${photoOnly ? '<p class="modal-intro">Look toward the camera. Saving a capture shares your new profile photo with your teacher.</p>' : enrollment ? `<p class="modal-intro">${context.kind === 'student-enroll' ? 'Setting up face check-in for ' : 'Enrolling '}<strong>${escapeHtml(context.name)}</strong> · ${escapeHtml(context.participantCode)}. Your face descriptor is encrypted for attendance.</p>` : '<p class="modal-intro">Look toward the camera. One face at a time works best. This scan sends a face descriptor for matching and saves a cropped photo with a successful attendance record.</p>'}
    <div class="modal-camera" id="modal-camera"><div class="camera-placeholder camera-placeholder-modal"><div class="camera-glyph">⌾</div><strong>Camera is off</strong><span>Choose below to allow camera access.</span></div></div>
    ${photoOnly ? '<label class="consent-check student-consent-check"><input id="share-capture-photo" type="checkbox"><span>I consent to saving this capture as an encrypted profile photo that my teacher can see.</span></label>' : ''}
    ${context.sharePhoto ? '<p class="modal-intro">Saving enrollment will also share this capture as your profile photo.</p>' : ''}
    <div class="camera-error" id="camera-error" aria-live="polite"></div>
    ${photoOnly ? '' : '<div class="modal-footnote"><span>ⓘ</span> Face matching is approximate and does not check liveness or prove identity.</div>'}
    <div class="modal-actions"><button class="button button-outline" data-close>Cancel</button><button class="button button-primary" data-modal-action="start">Start camera</button><button class="button button-dark" data-modal-action="finish" disabled>${photoOnly ? 'Save and share photo' : enrollment ? 'Save enrollment' : 'Scan, save photo & check in'}</button></div>`);
  document.querySelector('[data-modal-action="start"]').addEventListener('click', startCamera);
  document.querySelector('[data-modal-action="finish"]').addEventListener('click', finishCameraAction);
}

async function ensureModels() {
  if (modelsReady) return true;
  if (!modelsPromise) {
    modelsPromise = import('@vladmandic/face-api').then(async library => {
      faceapi = library;
      await Promise.all([
        faceapi.nets.tinyFaceDetector.loadFromUri(MODEL_PATH),
        faceapi.nets.faceLandmark68Net.loadFromUri(MODEL_PATH),
        faceapi.nets.faceRecognitionNet.loadFromUri(MODEL_PATH),
      ]);
      modelsReady = true;
      return true;
    }).catch(error => {
      modelsPromise = null;
      throw error;
    });
  }
  return modelsPromise;
}

async function startCamera() {
  const context = cameraContext;
  const error = document.querySelector('#camera-error');
  const startButton = document.querySelector('[data-modal-action="start"]');
  error.textContent = '';
  startButton.disabled = true;
  startButton.textContent = 'Loading local models…';
  try {
    await ensureModels();
    if (cameraContext !== context) return;
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera access requires HTTPS or localhost and a supported browser.');
    const nextStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false });
    if (cameraContext !== context) {
      nextStream.getTracks().forEach(track => track.stop());
      return;
    }
    stream = nextStream;
    const camera = document.querySelector('#modal-camera');
    camera.innerHTML = '<video class="camera-video" autoplay muted playsinline></video><span class="live-badge"><i></i> LIVE PREVIEW · NOT RECORDED</span>';
    const video = camera.querySelector('video');
    video.srcObject = stream;
    await video.play();
    if (cameraContext !== context) return;
    startButton.hidden = true;
    document.querySelector('[data-modal-action="finish"]').disabled = false;
    if (cameraContext.kind === 'attendance' || cameraContext.kind === 'student-attendance') {
      document.querySelector('.modal-camera').insertAdjacentHTML('beforeend', '<p class="camera-consent-line">By scanning, you agree to save this photo with a successful attendance record.</p>');
    }
  } catch (reason) {
    if (cameraContext !== context) return;
    if (stream) {
      stream.getTracks().forEach(track => track.stop());
      stream = null;
    }
    startButton.disabled = false;
    startButton.textContent = 'Try camera again ↗';
    error.textContent = reason?.name === 'NotAllowedError'
      ? 'Camera permission was denied. Allow camera access in your browser settings, then try again.'
      : `Could not start camera: ${reason?.message || 'check camera access and local model files.'}`;
  }
}

async function finishCameraAction() {
  const context = cameraContext;
  if (!context || context.processing) return;
  context.processing = true;
  const button = document.querySelector('[data-modal-action="finish"]');
  const error = document.querySelector('#camera-error');
  const photoOnly = context.kind === 'profile-photo';
  const attendanceCapture = context.kind === 'student-attendance' || context.kind === 'attendance';
  const sharePhoto = photoOnly ? document.querySelector('#share-capture-photo')?.checked : context.sharePhoto;
  button.disabled = true;
  button.textContent = 'Looking for a face…';
  error.textContent = '';
  try {
    if (photoOnly && !sharePhoto) throw new Error('Check the consent box to save and share your face photo.');
    const video = document.querySelector('#modal-camera video');
    let frame = video;
    if (sharePhoto || attendanceCapture) {
      frame = document.createElement('canvas');
      frame.width = video.videoWidth;
      frame.height = video.videoHeight;
      frame.getContext('2d').drawImage(video, 0, 0);
    }
    const options = new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.5 });
    let result;
    if (context.kind === 'student-enroll' || attendanceCapture) {
      const faces = await faceapi.detectAllFaces(frame, options).withFaceLandmarks().withFaceDescriptors();
      if (faces.length > 1) throw new Error('Only one person should be visible. Ask others to step out of frame.');
      result = faces[0];
    } else {
      const detection = faceapi.detectSingleFace(frame, options);
      result = photoOnly ? await detection : await detection.withFaceLandmarks().withFaceDescriptor();
    }
    if (cameraContext !== context) return;
    if (!result) throw new Error('No clear face found. Improve the light, face the camera and try again.');
    if (photoOnly) {
      await api.saveStudentPhoto(profileJpeg(frame, frame.width, frame.height, result.box), CONSENT_VERSION);
      if (cameraContext !== context) return;
      stopCamera();
      document.querySelector('#modal-root').innerHTML = '';
      await loadWorkspace();
      notify('Your new face photo is visible to your teacher.');
    } else if (context.kind === 'enroll') {
      const { name, participantCode } = context;
      await attendanceAction('enroll', {
        name, participantCode, descriptor: Array.from(result.descriptor),
        consented: true, consentVersion: CONSENT_VERSION,
      });
      if (cameraContext !== context) return;
      stopCamera();
      document.querySelector('#modal-root').innerHTML = '';
      activeView = 'Participants';
      await loadWorkspace();
      notify(`${name} was enrolled in the secure group roster.`);
    } else if (context.kind === 'student-enroll') {
      const imageData = sharePhoto ? profileJpeg(frame, frame.width, frame.height, result.detection.box) : undefined;
      await api.enrollStudentFace(Array.from(result.descriptor), CONSENT_VERSION, imageData);
      if (cameraContext !== context) return;
      stopCamera();
      document.querySelector('#modal-root').innerHTML = '';
      await loadWorkspace();
      notify(sharePhoto ? 'Done. Your face is registered and your profile photo was shared.' : 'Done. Your face is registered for attendance.');
    } else if (context.kind === 'student-attendance') {
      if (!attendanceWindowOpen()) throw new Error('The check-in window has closed.');
      button.textContent = 'Checking location…';
      const location = await checkInLocation(context, button);
      if (cameraContext !== context) return;
      const photo = profileJpeg(frame, frame.width, frame.height, result.detection.box, 320);
      await api.studentCheckIn(Array.from(result.descriptor), location, photo);
      if (cameraContext !== context) return;
      stopCamera();
      document.querySelector('#modal-root').innerHTML = '';
      await loadWorkspace();
      notify('Your attendance was recorded and synced to your teacher.');
    } else {
      if (!attendanceWindowOpen()) throw new Error('The check-in window has closed.');
      const photo = profileJpeg(frame, frame.width, frame.height, result.detection.box, 320);
      await attendanceAction('face-checkin', { descriptor: Array.from(result.descriptor), capturePhoto: photo });
      if (cameraContext !== context) return;
      stopCamera();
      document.querySelector('#modal-root').innerHTML = '';
      if (currentRole === 'admin') await loadWorkspace();
      else render();
      notify('Attendance was securely recorded.');
    }
  } catch (reason) {
    if (cameraContext !== context) return;
    error.textContent = reason?.message || 'Could not process this frame. Please try again.';
    button.disabled = false;
    button.textContent = photoOnly ? 'Save and share photo' : ['enroll', 'student-enroll'].includes(context.kind) ? 'Try capture again' : 'Try scan again';
  } finally {
    context.processing = false;
  }
}

function stopCamera() {
  const context = cameraContext;
  cameraContext = null;
  context?.cancelLocation?.();
  if (stream) {
    stream.getTracks().forEach(track => track.stop());
    stream = null;
  }
}

async function deleteParticipant(id) {
  const person = data.participants.find(item => item.id === id);
  if (!person || !window.confirm(`Delete ${person.name}, their encrypted face template, and all their attendance records from the shared database? This cannot be undone.`)) return;
  try {
    await api.deleteParticipant(id);
    await loadWorkspace();
    notify('Participant, face template and attendance records were deleted.');
  } catch (error) {
    notify(error.message || 'Could not delete the participant.', 'error');
  }
}

async function deleteRecord(id) {
  if (!window.confirm('Delete this attendance record from the shared database? This cannot be undone.')) return;
  try {
    await api.deleteRecord(id);
    await loadWorkspace();
    notify('Attendance record deleted.');
  } catch (error) {
    notify(error.message || 'Could not delete the attendance record.', 'error');
  }
}

async function clearAll() {
  if (!data.participants.length && !data.records.length && !data.studentRegistrationRequests?.length) { notify('There is no group data to delete.'); return; }
  if (!window.confirm('Permanently delete all participants, face templates, attendance records and pending student requests in the shared database? This cannot be undone.')) return;
  try {
    await attendanceAction('delete-all');
    await loadWorkspace();
    notify('All group attendance data was deleted.');
  } catch (error) {
    notify(error.message || 'Could not delete the group data.', 'error');
  }
}

async function manualCheckIn() {
  const personId = document.querySelector('#manual-person')?.value;
  const person = data.participants.find(item => item.id === personId);
  if (!person) { notify('Choose a participant first.', 'error'); return; }
  if (!window.confirm(`Record an urgent manual check-in for ${person.name}? Confirm their identity in person first.`)) return;
  try {
    await attendanceAction('manual-checkin', { participantId: person.id });
    await loadWorkspace();
    notify(`${person.name} was checked in by staff.`);
  } catch (error) {
    notify(error.message || 'Could not save attendance.', 'error');
  }
}

function csvCell(value) {
  let text = String(value ?? '');
  if (/^[\t\r\n ]*[=+\-@]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

function exportCsv() {
  const people = new Map(data.participants.map(person => [person.id, person]));
  const records = data.records.map(record => {
    const participant = people.get(record.participantId);
    return participant ? [record.date, participant.name, participant.participantCode, formatTime(record.timestamp), record.method === 'face' ? 'Face matched' : 'Staff assisted'] : null;
  }).filter(Boolean).sort((a, b) => a[0].localeCompare(b[0]) || a[3].localeCompare(b[3]));
  const csv = [['Date (Asia/Kolkata)', 'Participant name', 'Participant ID', 'Check-in time (IST)', 'Method'], ...records]
    .map(row => row.map(csvCell).join(',')).join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
  link.download = `aarohan-attendance-${todayKey()}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  notify('Attendance CSV downloaded to this device.');
}

if (neonService) {
  const logo = new Image();
  logo.onload = () => {
    brandLogo = logo.src;
    document.querySelectorAll('.brand-logo').forEach(image => { image.src = brandLogo; });
  };
  logo.src = `${neonService}/logo.png`;
}
window.addEventListener('pagehide', () => {
  stopCalendarEvents();
  if (cameraContext) {
    stopCamera();
    document.querySelector('#modal-root')?.replaceChildren();
  }
});
window.addEventListener('pageshow', () => {
  if (['admin', 'student'].includes(currentRole)) startCalendarEvents();
});
const resetToken = new URLSearchParams(location.hash.slice(1)).get('reset');
if (resetToken) {
  history.replaceState(null, '', location.pathname + location.search);
  renderPasswordReset(resetToken);
} else {
  loadWorkspace();
}
window.setInterval(refreshSessionStatus, 15_000);
