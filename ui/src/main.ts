import './core/host';
import { createApp, watch } from 'vue';
import { installOrcaUI } from '@orca-plugins/ui-foundation/src';
import { boot } from './core/boot';
import { locale, setHostLanguage } from './core/i18n';
import { followHostTheme } from './core/theme';
import './styles.css';
import App from './App.vue';
import PrintApp from './print/PrintApp.vue';

document.body.classList.add('orca-ui');
setHostLanguage(boot.lang);
followHostTheme();
const app = createApp(boot.mode === 'print' ? PrintApp : App);
// installOrcaUI() also moves OrcaSlicer's injected <style id="orca-plugin-defaults"> into the lowest cascade layer.
installOrcaUI(app, 'en', 'violet');
// The primitives' own texts (dialog close, empty lists) and the components' defaults follow <html lang>, in all seven
// languages (the foundation's UI_TEXT / OUI_TEXT), so the page language is all there is to set.
watch(locale, l => { document.documentElement.lang = l; }, { immediate: true });
app.mount('#app');
