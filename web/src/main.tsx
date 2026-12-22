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
import { App } from './App';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
