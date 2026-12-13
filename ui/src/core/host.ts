// Imported first by main.ts: before any other module asks for window.orca. In OrcaSlicer's Device tab (printer agents
// off, the printer preset's host is the upload bridge) the page is served by the plugin's bridge, without OrcaSlicer's
// window.orca: the foundation's browser host stands in for it (messages over the bridge, python/pagehost.py).
import { ref } from 'vue';
import { browserHostState, inBrowserHost, installBrowserHost, onBrowserHostState } from '@orca-plugins/ui-foundation/src/browserHost';
import { t } from './i18n';
import { boot } from './boot';

installBrowserHost({ offlineText: () => t('devicetab.offline') });

/** The page runs in OrcaSlicer's Device tab: what needs OrcaSlicer itself (Sync to project, its permission dialogs,
 *  the bridge's own settings) is off and says it works in the Kobra Control tab. */
export const deviceTab = inBrowserHost();
/** The bridge channel's state in the Device tab: refused (no key: outside OrcaSlicer, or its first load), offline. */
export const hostState = ref(browserHostState());
onBrowserHostState(next => { hostState.value = next; });
/** Web access (src/kobracontrol/webaccess.py): a browser signed in with the access token. It runs on the same browser
 *  transport as the Device tab, with the plugin's remote role: monitoring and printer controls, no Settings. */
export const remote = deviceTab && boot.remote === true;
