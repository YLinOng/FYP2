import { useEffect, useState } from 'react';

// The demo world never changes while the API runs, so one shared fetch serves every page.
let pending = null;
function loadWorld() {
  pending ||= fetch('/api/world').then(response => {
    if (!response.ok) throw new Error('The booking API is not available.');
    return response.json();
  }).catch(error => { pending = null; throw error; });
  return pending;
}

export function useWorld() {
  const [world, setWorld] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    loadWorld().then(value => { if (live) setWorld(value); }).catch(failure => { if (live) setError(failure.message); });
    return () => { live = false; };
  }, []);
  return { world, error };
}
