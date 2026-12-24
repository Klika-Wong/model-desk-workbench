import React from 'react';
import ReactDOM from 'react-dom/client';
import ScreenRecovery from './components/ScreenRecovery';
import App from './App';
import { WorkbenchProvider } from './store';
import './components/stage-conversation.css';
import './index.css';
import './components/workspace-layout.css';
const root = ReactDOM.createRoot(document.getElementById('root')!);
function render() { root.render(<React.StrictMode><ScreenRecovery><WorkbenchProvider><App/></WorkbenchProvider></ScreenRecovery></React.StrictMode>); }
window.addEventListener("workbench:appearance", render);
render();
