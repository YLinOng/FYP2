import { useEffect, useState } from 'react';
import { useAuth } from '../auth/AuthProvider';

// All 40 shops, best-reviewed first (the API's order).
export function useShops() {
  const { api } = useAuth();
  const [shops, setShops] = useState(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    api('/catalogue/shops', { signal: controller.signal }).then(setShops)
      .catch(failure => { if (failure.name !== 'AbortError') setError(failure.message); });
    return () => controller.abort();
  }, [api, reload]);
  return { shops, error, retry: () => setReload(value => value + 1) };
}
