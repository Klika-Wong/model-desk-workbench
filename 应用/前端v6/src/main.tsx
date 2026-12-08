import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { WorkbenchProvider } from './store';
import './components/stage-conversation.css';
import './index.css';
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><WorkbenchProvider><App/></WorkbenchProvider></React.StrictMode>);
