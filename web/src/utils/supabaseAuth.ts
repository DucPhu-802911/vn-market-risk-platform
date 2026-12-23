import { createClient, type SupabaseClient } from '@supabase/supabase-js';

/**
 * One auth client per project for the whole page. Opening the desk again must not create another:
 * two clients on the same storage key log a warning and can race on token refresh.
 * Auth only: it never calls `.from(...)`; every desk read and write goes through FastAPI.
 */
const clients = new Map<string, SupabaseClient>();

export function sharedAuthClient(url: string, anonKey: string): SupabaseClient {
  const key = `${url}::${anonKey}`;
  let client = clients.get(key);
  if (!client) {
    client = createClient(url, anonKey, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: false },
    });
    clients.set(key, client);
  }
  return client;
}
