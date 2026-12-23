import React from 'react';
import ReactDOM from 'react-dom/client';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';
import './styles/fonts.css';
import './styles/tokens.css';
import './styles/koyfin.css';
import './styles/ui.css';
import './styles/shell.css';
import './styles/screens/today.css';
import './styles/screens/security.css';
import './styles/screens/desk.css';
import './styles/screens/stress.css';
import './styles/screens/common.css';
import './styles/screens/scorecard.css';
import './styles/screens/alerts.css';
import './styles/screens/brief.css';
import './styles/screens/validation.css';
import './styles/screens/pipeline.css';
import './styles/screens/ai.css';
import { App } from './App';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
