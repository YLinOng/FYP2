export class ApiError extends Error {
  constructor(message, status, body = null) { super(message); this.status = status; this.body = body; }
}

export function errorMessage(body) {
  if (typeof body?.detail === 'string') return body.detail;
  if (Array.isArray(body?.detail)) return body.detail.map(item => `${item.loc?.slice(1).join(' ') || 'Request'}: ${item.msg}`).join('; ');
  return 'The request could not be completed. Please try again.';
}

export function createApi(getToken = () => null, onExpired = () => {}) {
  return async function api(path, { method = 'GET', body, signal, form = false } = {}) {
    const token = getToken();
    const headers = { Accept: 'application/json' };
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers['Content-Type'] = form ? 'application/x-www-form-urlencoded' : 'application/json';
    let response;
    try {
      response = await fetch(`/api${path}`, { method, headers, body: body === undefined ? undefined : form ? new URLSearchParams(body).toString() : JSON.stringify(body), signal });
    } catch (error) {
      if (error.name === 'AbortError') throw error;
      throw new ApiError('Cannot reach the booking API. Check that the backend is running, then retry.', 0);
    }
    let data;
    try { data = response.status === 204 ? null : await response.json(); }
    catch { throw new ApiError('The API returned an unreadable response. Please retry.', response.status); }
    if (!response.ok) {
      if (response.status === 401 && token && path !== '/accounts/login') onExpired();
      throw new ApiError(errorMessage(data), response.status, data);
    }
    return data;
  };
}
