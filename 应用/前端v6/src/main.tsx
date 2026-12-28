import React from 'react';
import ReactDOM from 'react-dom/client';
import ScreenRecovery from './components/ScreenRecovery';
import App from './App';
import { WorkbenchProvider } from './store';
import { prepareUiLanguage } from './i18n';
import './components/stage-conversation.css';
import './index.css';
import './components/workspace-layout.css';
import { installStandbyGuard } from './standby';
installStandbyGuard();
const root = ReactDOM.createRoot(document.getElementById('root')!);
async function render() {
  if (document.documentElement.lang === 'en') {
    try { await prepareUiLanguage(); }
    catch { console.warn('English labels unavailable. Using Chinese.'); }
    if (document.documentElement.lang !== 'en') return;
  }
  root.render(<React.StrictMode><ScreenRecovery><WorkbenchProvider><App/></WorkbenchProvider></ScreenRecovery></React.StrictMode>);
}
window.addEventListener("workbench:appearance", render);
void render();
