import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { SupabaseClient } from '@supabase/supabase-js';
import { LogIn, LogOut, RefreshCw } from 'lucide-react';
import type { DemoLoginInfo, DeskSession, DeskSessionResponse } from '../types/desk';
import { API_BASE_URL, wakeApi } from '../utils/apiEngine';
import { DeskApiError, fetchDeskSession } from '../utils/deskApi';
import { scrollPage } from '../utils/route';
import { sharedAuthClient } from '../utils/supabaseAuth';
import { fmtStamp } from './desk/parts';
import { Button, Input, Notice, StatusLabel } from './ui';

/** `waking`: the API is on free hosting and may need up to a minute to start. */
export type DeskPhase = 'loading' | 'waking' | 'ready' | 'offline';

export interface DeskLoginProps {
  onSession: (session: DeskSession | null) => void;
  session?: DeskSession | null;
  retrySignal?: number;
  onPhase?: (phase: DeskPhase, message?: string) => void;
  /** Where the signed-in line goes. The sign-in card stays where this component is. */
  accountSlot?: HTMLElement | null;
  /** On screens that need no sign-in the card goes to that place too, below the content. */
  signInLast?: boolean;
}

const DEFAULT_RESET_NOTICE =
  'Nightly at 00:17 ICT (17:17 UTC); retired demo workspaces retained 7 days';

function toDeskSession(
  resp: DeskSessionResponse,
  tokens?: { accessToken: string | null; refreshToken: string | null; expiresAt: number | null }
): DeskSession {
  return {
    accessToken: tokens?.accessToken ?? null,
    refreshToken: tokens?.refreshToken ?? null,
    expiresAt: tokens?.expiresAt ?? null,
    actor: resp.actor,
    role: resp.role,
    workspaceId: resp.workspace_id,
    generation: resp.generation,
    currentPolicyId: resp.current_policy_id,
    demoLogin: resp.demo_login,
  };
}

function toSignedOutVisitorSession(prev: DeskSession | null): DeskSession | null {
  if (!prev) return null;
  return {
    accessToken: null,
    refreshToken: null,
    expiresAt: null,
    actor: {
      user_id: null,
      email: null,
      authenticated: false,
    },
    role: 'visitor',
    workspaceId: prev.workspaceId,
    generation: prev.generation,
    currentPolicyId: prev.currentPolicyId,
    demoLogin: prev.demoLogin,
  };
}

export const DeskLogin: React.FC<DeskLoginProps> = ({
  onSession,
  session: externalSession,
  retrySignal = 0,
  onPhase,
  accountSlot = null,
  signInLast = false,
}) => {
  const [internalSession, setInternalSession] = useState<DeskSession | null>(
    externalSession ?? null
  );
  const [busy, setBusy] = useState<boolean>(false);
  const [initializing, setInitializing] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [renewed, setRenewed] = useState<string | null>(null);
  const [showCustomForm, setShowCustomForm] = useState<boolean>(false);
  const [email, setEmail] = useState<string>('');
  const [password, setPassword] = useState<string>('');

  const supabaseRef = useRef<SupabaseClient | null>(null);
  const supabaseKeyRef = useRef<string>('');
  const authSubRef = useRef<{ unsubscribe: () => void } | null>(null);
  const authGenRef = useRef<number>(0);
  const onSessionRef = useRef(onSession);
  onSessionRef.current = onSession;
  const onPhaseRef = useRef(onPhase);
  onPhaseRef.current = onPhase;

  const session = externalSession ?? internalSession;
  const sessionRef = useRef<DeskSession | null>(session);
  sessionRef.current = session;

  const publishSession = useCallback((next: DeskSession | null) => {
    sessionRef.current = next;
    setInternalSession(next);
    onSessionRef.current(next);
  }, []);

  const clearAuthenticationImmediately = useCallback((): number => {
    const gen = ++authGenRef.current;
    publishSession(toSignedOutVisitorSession(sessionRef.current));
    return gen;
  }, [publishSession]);

  const refreshVisitorMetadata = useCallback(
    async (expectedGen: number) => {
      try {
        const visitorResp = await fetchDeskSession(null);
        if (authGenRef.current !== expectedGen) return;
        publishSession(toDeskSession(visitorResp));
      } catch (err) {
        if (authGenRef.current !== expectedGen) return;
        setError(err instanceof DeskApiError ? err.message : 'Unable to refresh visitor metadata.');
      }
    },
    [publishSession]
  );

  const getAuthClient = useCallback(
    (demoLogin?: DemoLoginInfo | null): SupabaseClient | null => {
      const url = (demoLogin?.supabase_url ?? '').trim();
      const anonKey = (demoLogin?.supabase_anon_key ?? '').trim();
      if (!url || !anonKey) return null;
      const cacheKey = `${url}::${anonKey}`;
      if (supabaseRef.current && supabaseKeyRef.current === cacheKey) {
        return supabaseRef.current;
      }
      const client = sharedAuthClient(url, anonKey);
      authSubRef.current?.unsubscribe();
      const { data: listener } = client.auth.onAuthStateChange((event, authSession) => {
        if (event === 'SIGNED_OUT') {
          const cur = sessionRef.current;
          const hadAuth = Boolean(
            cur && (cur.accessToken || cur.actor.authenticated || cur.role !== 'visitor')
          );
          if (hadAuth) {
            const gen = clearAuthenticationImmediately();
            void refreshVisitorMetadata(gen);
          }
          return;
        }
        if (event === 'TOKEN_REFRESHED' && authSession?.access_token) {
          const gen = authGenRef.current;
          void fetchDeskSession(authSession.access_token)
            .then((verified) => {
              if (authGenRef.current !== gen) return;
              publishSession(
                toDeskSession(verified, {
                  accessToken: authSession.access_token,
                  refreshToken: authSession.refresh_token ?? null,
                  expiresAt: authSession.expires_at ?? null,
                })
              );
            })
            .catch(() => {
              // Keep existing UI state; next panel request surfaces auth/network error visibly.
            });
        }
      });
      authSubRef.current = listener?.subscription ?? null;
      supabaseRef.current = client;
      supabaseKeyRef.current = cacheKey;
      return client;
    },
    [clearAuthenticationImmediately, publishSession, refreshVisitorMetadata]
  );

  useEffect(() => {
    return () => {
      authSubRef.current?.unsubscribe();
      authSubRef.current = null;
    };
  }, []);

  const bootstrapSession = useCallback(async () => {
    const gen = ++authGenRef.current;
    setInitializing(true);
    setError(null);
    if (!sessionRef.current) onPhaseRef.current?.('loading');
    // A sleeping host can also hold the first request open instead of refusing it.
    const slow = window.setTimeout(() => {
      if (authGenRef.current === gen && !sessionRef.current) onPhaseRef.current?.('waking');
    }, 5000);
    try {
      let anonResp: DeskSessionResponse;
      try {
        anonResp = await fetchDeskSession(null);
      } catch (err) {
        const asleep = API_BASE_URL && !sessionRef.current && err instanceof DeskApiError && err.isNetworkError;
        if (!asleep || authGenRef.current !== gen) throw err;
        onPhaseRef.current?.('waking');
        if (!(await wakeApi())) throw err;
        anonResp = await fetchDeskSession(null);
      }
      window.clearTimeout(slow);
      if (authGenRef.current !== gen) return;
      onPhaseRef.current?.('ready');
      const client = getAuthClient(anonResp.demo_login);
      if (client) {
        const { data } = await client.auth.getSession();
        if (authGenRef.current !== gen) return;
        const existing = data.session;
        if (existing?.access_token) {
          try {
            const authedResp = await fetchDeskSession(existing.access_token);
            if (authGenRef.current !== gen) return;
            publishSession(
              toDeskSession(authedResp, {
                accessToken: existing.access_token,
                refreshToken: existing.refresh_token ?? null,
                expiresAt: existing.expires_at ?? null,
              })
            );
            return;
          } catch (authErr) {
            if (authGenRef.current !== gen) return;
            if (authErr instanceof DeskApiError && authErr.status === 401) {
              await client.auth.signOut().catch(() => {});
            }
          }
        }
      }
      if (authGenRef.current !== gen) return;
      publishSession(toDeskSession(anonResp));
    } catch (err) {
      window.clearTimeout(slow);
      if (authGenRef.current !== gen) return;
      const msg =
        err instanceof DeskApiError
          ? err.message
          : 'Unable to reach /api/desk/session. Offline mode active.';
      setError(msg);
      // Preserve last known read session when already loaded so panels can retain their stale snapshots.
      if (!sessionRef.current) {
        publishSession(null);
        onPhaseRef.current?.('offline', msg);
      }
    } finally {
      if (authGenRef.current === gen) {
        setInitializing(false);
      }
    }
  }, [getAuthClient, publishSession]);

  useEffect(() => {
    void bootstrapSession();
  }, [bootstrapSession, retrySignal]);

  const signInWithCredentials = async (loginEmail: string, loginPassword: string) => {
    setError(null);
    const trimmedEmail = loginEmail.trim();
    if (!trimmedEmail || !loginPassword) {
      setError('Email and password are required to sign in.');
      return;
    }

    const demoLogin = session?.demoLogin;
    const client = getAuthClient(demoLogin);
    if (!client) {
      setError('Supabase Auth configuration is unavailable from /api/desk/session.');
      return;
    }

    setBusy(true);
    const gen = ++authGenRef.current;
    try {
      const { data, error: signInError } = await client.auth.signInWithPassword({
        email: trimmedEmail,
        password: loginPassword,
      });
      if (authGenRef.current !== gen) return;
      if (signInError || !data.session?.access_token) {
        setError(signInError?.message || 'Sign-in rejected by Supabase Auth.');
        return;
      }

      const verified = await fetchDeskSession(data.session.access_token);
      if (authGenRef.current !== gen) return;
      publishSession(
        toDeskSession(verified, {
          accessToken: data.session.access_token,
          refreshToken: data.session.refresh_token ?? null,
          expiresAt: data.session.expires_at ?? null,
        })
      );
      setShowCustomForm(false);
      setPassword('');
    } catch (err) {
      if (authGenRef.current !== gen) return;
      if (err instanceof DeskApiError) {
        setError(`Authentication failed (${err.status}): ${err.message}`);
      } else {
        setError(err instanceof Error ? err.message : 'Unable to complete sign-in.');
      }
    } finally {
      if (authGenRef.current === gen) {
        setBusy(false);
      }
    }
  };

  const handleRefreshSession = async () => {
    setError(null);
    setRenewed(null);
    const client = getAuthClient(session?.demoLogin);
    if (!client) {
      await bootstrapSession();
      return;
    }
    setBusy(true);
    const gen = ++authGenRef.current;
    try {
      const { data, error: refreshErr } = await client.auth.refreshSession();
      if (authGenRef.current !== gen) return;
      if (refreshErr || !data.session?.access_token) {
        const status = (refreshErr as { status?: number } | null)?.status;
        const { data: current } = await client.auth
          .getSession()
          .catch(() => ({ data: { session: null } }));
        if (!current.session?.access_token || status === 400 || status === 401) {
          const clearedGen = clearAuthenticationImmediately();
          await client.auth.signOut().catch(() => {});
          void refreshVisitorMetadata(clearedGen);
        }
        setError(refreshErr?.message || 'Session refresh failed; please sign in again.');
        return;
      }
      const verified = await fetchDeskSession(data.session.access_token);
      if (authGenRef.current !== gen) return;
      publishSession(
        toDeskSession(verified, {
          accessToken: data.session.access_token,
          refreshToken: data.session.refresh_token ?? null,
          expiresAt: data.session.expires_at ?? null,
        })
      );
      const until = data.session.expires_at ? fmtStamp(new Date(data.session.expires_at * 1000).toISOString()) : null;
      setRenewed(until ? `Session renewed until ${until}.` : 'Session renewed.');
    } catch (err) {
      if (authGenRef.current !== gen) return;
      setError(err instanceof DeskApiError ? err.message : 'Failed to refresh desk session.');
    } finally {
      setBusy(false);
    }
  };

  const handleSignOut = async () => {
    setError(null);
    setRenewed(null);
    // The sign-in card comes back at the top of the page.
    scrollPage(0);
    setBusy(true);
    const demoLogin = sessionRef.current?.demoLogin;
    // Clear local and parent auth immediately before Supabase sign-out or visitor metadata fetch.
    const gen = clearAuthenticationImmediately();
    try {
      const client = getAuthClient(demoLogin);
      if (client) {
        await client.auth.signOut().catch(() => {});
      }
      await refreshVisitorMetadata(gen);
    } finally {
      setBusy(false);
    }
  };

  const demoLogin = session?.demoLogin;
  const resetNotice = demoLogin?.reset_schedule || DEFAULT_RESET_NOTICE;
  const isAuthed = Boolean(session?.actor.authenticated && session.accessToken);
  const locked = busy || initializing;
  const generation = session?.generation ?? null;
  const workspaceNote = (
    <span title={resetNotice}>
      {generation !== null && <span data-testid="desk-generation-badge">Demo workspace, gen {generation}. </span>}
      Resets: {resetNotice}
    </span>
  );

  // No session at all: the desk shows the reason and the retry button itself.
  if (!session) return null;

  const card = (
      <div className="desk-login" data-testid="desk-login-bar">
        {error && (
          <Notice tone="danger" action={<Button size="s" disabled={busy} onClick={() => void bootstrapSession()}>Retry</Button>}>
            {error}
          </Notice>
        )}
        {!isAuthed && (
          <section className="panel desk-signin" aria-label="Demo sign-in">
            <div className="desk-signin-main">
              <p>
                <strong data-testid="desk-role-badge">Visitor, read only.</strong> Sign in with a demo account to
                decide as the maker or approve as the checker.
              </p>
              <div className="desk-buttons">
                {demoLogin?.enabled && demoLogin.maker_email && demoLogin.maker_password && (
                  <Button size="s" disabled={locked} onClick={() => void signInWithCredentials(demoLogin.maker_email!, demoLogin.maker_password!)}>
                    Sign in as maker
                  </Button>
                )}
                {demoLogin?.enabled && demoLogin.checker_email && demoLogin.checker_password && (
                  <Button size="s" disabled={locked} onClick={() => void signInWithCredentials(demoLogin.checker_email!, demoLogin.checker_password!)}>
                    Sign in as checker
                  </Button>
                )}
                <Button variant="ghost" size="s" disabled={locked} aria-expanded={showCustomForm} onClick={() => setShowCustomForm((v) => !v)}>
                  {showCustomForm ? 'Hide email login' : 'Email login'}
                </Button>
              </div>
            </div>
            {showCustomForm && (
              <form
                className="desk-signin-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  void signInWithCredentials(email, password);
                }}
              >
                <Input type="email" aria-label="Demo email" placeholder="Email address" value={email} onChange={(e) => setEmail(e.target.value)} disabled={busy} required />
                <Input type="password" aria-label="Demo password" placeholder="Password" value={password} onChange={(e) => setPassword(e.target.value)} disabled={busy} required />
                <Button type="submit" icon={<LogIn size={16} />} busy={busy}>Sign in</Button>
              </form>
            )}
            {demoLogin?.enabled && (
              <div className="desk-creds" data-testid="desk-demo-credentials">
                {demoLogin.maker_email && (
                  <span>
                    Maker: <b>{demoLogin.maker_email}</b>
                    {demoLogin.maker_password && <> / <span data-secret>{demoLogin.maker_password}</span></>}
                  </span>
                )}
                {demoLogin.checker_email && (
                  <span>
                    Checker: <b>{demoLogin.checker_email}</b>
                    {demoLogin.checker_password && <> / <span data-secret>{demoLogin.checker_password}</span></>}
                  </span>
                )}
                <span>Public demo accounts. They can only write to the demo workspace.</span>
                {workspaceNote}
              </div>
            )}
          </section>
        )}
      </div>
  );

  return (
    <>
      {signInLast && !isAuthed && !error && accountSlot ? createPortal(card, accountSlot) : card}
      {isAuthed && accountSlot && createPortal(
        <div className="desk-account">
          <span data-testid="desk-role-badge">
            <StatusLabel tone="neutral">{session.role === 'maker' ? 'Maker, analyst' : session.role === 'checker' ? 'Checker, head of risk' : 'Visitor, read only'}</StatusLabel>
          </span>
          <span className="desk-account-who">{session.actor.email}</span>
          <span className="desk-account-note">{workspaceNote}</span>
          <span role="status">{renewed}</span>
          <span className="desk-buttons">
            <Button variant="link" icon={<RefreshCw size={15} />} disabled={busy} onClick={() => void handleRefreshSession()}>Renew session</Button>
            <Button variant="link" icon={<LogOut size={15} />} disabled={busy} onClick={() => void handleSignOut()}>Sign out</Button>
          </span>
        </div>,
        accountSlot
      )}
    </>
  );
};
