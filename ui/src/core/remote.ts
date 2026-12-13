// Web access (src/kobracontrol/webaccess.py): the session lives in an HttpOnly cookie the page never sees. Signing out
// asks the server to end it, then reloads: without a session the server answers with its sign-in page.
type Fetch = (path: string, init: RequestInit) => Promise<{ ok: boolean; status: number }>;

/** End this browser's session (POST /logout, same-origin), then load the page again (the sign-in form). */
export async function signOut(fetcher: Fetch = (p, i) => fetch(p, i), reload: () => void = () => location.reload()): Promise<void> {
  try {
    await fetcher('/logout', { method: 'POST', cache: 'no-store', credentials: 'same-origin' });
  } finally {
    reload();
  }
}

/** Web access host names as typed in Settings (commas or spaces between them) -> the list the plugin stores. */
export const hostList = (text: string): string[] => [...new Set(text.split(/[\s,]+/).map(h => h.trim().toLowerCase()).filter(Boolean))];
