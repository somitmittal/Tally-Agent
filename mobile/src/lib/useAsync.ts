import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../api/client';

export interface AsyncState<T> { data: T | null; error: string | null; loading: boolean; reload: () => void; }

/** Load with explicit loading / error / empty handling; stale results dropped. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn); fnRef.current = fn;
  const reload = useCallback(() => setTick(t => t + 1), []);
  useEffect(() => {
    let live = true;
    setLoading(true); setError(null);
    fnRef.current()
      .then(d => { if (live) { setData(d); setLoading(false); } })
      .catch((e: unknown) => {
        if (live) { setError(e instanceof ApiError ? e.message : 'Something went wrong. Please try again.'); setLoading(false); }
      });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, reload };
}
