import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_URL, ApiHealth, probeApiHealth, resetApiHealthProbe, wakeApi } from './apiEngine';

/** `static`: this copy of the site has no server. `offline`: there is one, but it did not answer. */
export type ApiState = 'checking' | 'waking' | 'live' | 'offline' | 'static';

/** Whether the live API answers. A sleeping free-tier server is woken, which can take about a minute. */
export function useApiHealth(): { state: ApiState; health: ApiHealth | null; retry: () => void; markFailed: () => void } {
  const [state, setState] = useState<ApiState>('checking');
  const [health, setHealth] = useState<ApiHealth | null>(null);
  const run = useRef(0);

  const check = useCallback(async () => {
    const id = ++run.current;
    const settle = (next: ApiState, h: ApiHealth | null = null) => {
      if (id !== run.current) return;
      setHealth(h);
      setState(next);
    };
    settle('checking');
    const quick = await probeApiHealth();
    if (quick) return settle('live', quick);
    if (!API_BASE_URL) return settle('static');
    settle('waking');
    const woken = await wakeApi();
    settle(woken ? 'live' : 'offline', woken);
  }, []);

  useEffect(() => {
    void check();
    return () => {
      run.current += 1;
    };
  }, [check]);

  const retry = useCallback(() => {
    resetApiHealthProbe();
    void check();
  }, [check]);

  /** A request failed although the health check had passed: stop trusting it until the user retries. */
  const markFailed = useCallback(() => {
    run.current += 1;
    resetApiHealthProbe();
    setHealth(null);
    setState('offline');
  }, []);

  return { state, health, retry, markFailed };
}
