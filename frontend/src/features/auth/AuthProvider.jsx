import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { createApi } from '../../shared/api';

const AuthContext = createContext(null);
const TOKEN_KEY = 'easybook.token';

function readToken() { try { return window.sessionStorage.getItem(TOKEN_KEY); } catch { return null; } }
function writeToken(value) {
  try { if (value) window.sessionStorage.setItem(TOKEN_KEY, value); else window.sessionStorage.removeItem(TOKEN_KEY); } catch { /* memory only */ }
}

// The session token lives in sessionStorage, so a reload keeps you logged in and closing the tab logs you out.
export function AuthProvider({ children }) {
  const token = useRef(readToken());
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(!token.current);
  const [expired, setExpired] = useState(false);
  const clear = useCallback(() => { token.current = null; writeToken(null); setUser(null); }, []);
  const api = useMemo(() => createApi(() => token.current, () => { clear(); setExpired(true); }), [clear]);
  const logout = useCallback(async () => {
    try { await api('/accounts/logout', { method: 'POST' }); } catch { /* the local session is cleared regardless */ }
    clear();
  }, [api, clear]);
  const login = async values => {
    const result = await api('/accounts/login', { method: 'POST', form: true, body: { username: values.email, password: values.password } });
    token.current = result.access_token;
    try { setUser(await api('/accounts/me')); writeToken(result.access_token); setExpired(false); }
    catch (error) { clear(); throw error; }
  };
  useEffect(() => {
    if (!token.current) return;
    api('/accounts/me').then(setUser).catch(clear).finally(() => setReady(true));
  }, [api, clear]);
  return <AuthContext.Provider value={{ user, ready, expired, api, login, logout }}>{children}</AuthContext.Provider>;
}
export const useAuth = () => useContext(AuthContext);
