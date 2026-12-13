// Imported first by main.ts: before any other module asks for window.orca. In OrcaSlicer's Device tab (printer agents
// off, the printer preset's host is the upload bridge) the page is served by the plugin's bridge, without OrcaSlicer's
// window.orca: the foundation's browser host stands in for it (messages over the bridge, python/pagehost.py).
import { ref } from 'vue';
import { browserHostState, inBrowserHost, installBrowserHost, onBrowserHostState } from '@orca-plugins/ui-foundation/src/browserHost';
import { t } from './i18n';
import { boot } from './boot';

installBrowserHost({ offlineText: () => t('devicetab.offline') });

/** Web access (src/kobracontrol/webaccess.py): a browser signed in with the access token. It runs on the same browser
 *  transport as the Device tab, with the plugin's remote role: monitoring and printer controls, no Settings. Only the
 *  web access server serves the page with this flag (plugin.page_html remote=True). */
export const remote = boot.remote === true;
/** The page runs in OrcaSlicer's Device tab (or web access): what needs OrcaSlicer itself (Sync to project, its
 *  permission dialogs, the bridge's own settings) is off and says it works in the Kobra Control tab. */
export const deviceTab = inBrowserHost() || remote;
/** The bridge channel's state in the Device tab: refused (no key: outside OrcaSlicer, or its first load), offline. */
export const hostState = ref(browserHostState());
onBrowserHostState(next => { hostState.value = next; });
/** Whether this page may send a message (`kind`, and for "cmd" the command): always in OrcaSlicer; over web access only
 *  what the remote role lets through. The list is the server's own (webaccess.KINDS / COMMANDS, sent in the boot data),
 *  so the page and the server can't disagree; a page without it sends nothing outside monitoring. */
export function allowed(kind: string, cmd?: string): boolean {
  if (!remote) return true;
  const role = boot.role;
  return !!role && role.kinds.includes(kind) && (kind !== 'cmd' || (cmd !== undefined && role.commands.includes(cmd)));
}
/** Why a control is off over web access ('' when its message is allowed): one reason for every such control. */
export const remoteOff = (kind: string, cmd?: string): string => (allowed(kind, cmd) ? '' : t('web.inOrca'));
