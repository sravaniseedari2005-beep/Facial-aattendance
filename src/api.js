const isLocalPresentation = import.meta.env.DEV && /^\/demo\/?$/.test(window.location.pathname);
const configuredApiBaseUrl = (import.meta.env.VITE_API_BASE_URL || '').trim().replace(/\/+$/, '');
const API_BASE_URL = isLocalPresentation ? '/demo-api' : configuredApiBaseUrl;
const API_CONFIGURED = Boolean(API_BASE_URL) || import.meta.env.PROD;
const TOKEN_KEY = isLocalPresentation ? 'aarohan_demo_access_token' : 'aarohan_access_token';

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request(path, { method = 'GET', body } = {}) {
  if (!API_CONFIGURED) throw new Error('Backend configuration is missing.');
  const headers = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers,
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    cache: 'no-store',
    credentials: 'omit',
  });
  let result = null;
  try {
    result = await response.json();
  } catch {
    if (response.ok) throw new Error('The attendance service returned an invalid response.');
  }
  if (!response.ok) {
    if (response.status === 401 && token && sessionStorage.getItem(TOKEN_KEY) === token) {
      sessionStorage.removeItem(TOKEN_KEY);
      window.dispatchEvent(new Event('aarohan:session-expired'));
    }
    throw new ApiError(result?.detail || 'The attendance service could not complete the request.', response.status);
  }
  return result;
}

export const api = {
  isConfigured: () => API_CONFIGURED,
  signIn: (email, password) => request('/auth/login', {
    method: 'POST',
    body: { email, password },
  }),
  requestPasswordReset: email => request('/auth/password-reset', {
    method: 'POST', body: { email },
  }),
  completePasswordReset: (token, password) => request('/auth/password-reset/complete', {
    method: 'POST', body: { token, password },
  }),
  setupStatus: () => request('/auth/setup-status'),
  setupFirstAdmin: (email, password) => request('/auth/setup', {
    method: 'POST',
    body: { email, password },
  }),
  registerStudent: body => request('/auth/student-signup', {
    method: 'POST',
    body,
  }),
  currentUser: () => request('/auth/me'),
  workspace: () => request('/admin/workspace'),
  studentWorkspace: () => request('/student/workspace'),
  enrollStudentFace: (descriptor, consentVersion, imageData) => request('/student/face-template', {
    method: 'POST',
    body: { descriptor, consented: true, consentVersion, ...(imageData ? {
      profilePhoto: { imageData, consented: true, consentVersion },
    } : {}) },
  }),
  deleteStudentFace: () => request('/student/face-template', { method: 'DELETE' }),
  saveStudentPhoto: (imageData, consentVersion) => request('/student/profile-photo', {
    method: 'POST',
    body: { imageData, consented: true, consentVersion },
  }),
  deleteStudentPhoto: () => request('/student/profile-photo', { method: 'DELETE' }),
  studentCheckIn: (descriptor, location, capturePhoto) => request('/student/check-in', {
    method: 'POST',
    body: { descriptor, location, capturePhoto },
  }),
  attendanceCapture: id => request(`/attendance/records/${encodeURIComponent(id)}/capture`),
  approveRegistration: id => request(`/admin/registration-requests/${encodeURIComponent(id)}/approve`, { method: 'POST' }),
  rejectRegistration: id => request(`/admin/registration-requests/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  reviewLeaveRequest: (id, status) => request(`/admin/leave-requests/${encodeURIComponent(id)}/review`, { method: 'POST', body: { status } }),
  createLeaveRequest: body => request('/student/leave-requests', { method: 'POST', body }),
  saveTrainingDay: body => request('/admin/training-calendar', { method: 'POST', body }),
  removeTrainingDay: day => request(`/admin/training-calendar/${encodeURIComponent(day)}`, { method: 'DELETE' }),
  action: (action, values = {}) => request('/attendance/actions', {
    method: 'POST',
    body: { action, ...values },
  }),
  deleteParticipant: id => request(`/admin/participants/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  deleteRecord: id => request(`/admin/attendance/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  clearSession: () => sessionStorage.removeItem(TOKEN_KEY),
  saveSession: token => sessionStorage.setItem(TOKEN_KEY, token),
  hasSession: () => Boolean(sessionStorage.getItem(TOKEN_KEY)),
};
