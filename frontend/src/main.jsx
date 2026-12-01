import React from 'react';
import ReactDOM from 'react-dom/client';
import { App as AntApp, ConfigProvider } from 'antd';
import { BrowserRouter } from 'react-router-dom';
import enGB from 'antd/locale/en_GB';
import 'antd/dist/reset.css';
import './app/styles.css';
import './app/fyp2.css';
import App from './app/App';
import { AuthProvider } from './features/auth/AuthProvider';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode><ConfigProvider locale={enGB} theme={{ token: { colorPrimary: '#0f76ff', colorInfo: '#0f76ff', colorLink: '#0f76ff', colorText: '#19324d', colorTextSecondary: '#5b6b7f', colorBorder: '#d9e3ef', fontFamily: '"Segoe UI", Arial, sans-serif', fontSize: 15, borderRadius: 10, controlHeight: 42 }, components: { Card: { bodyPadding: 26 }, Button: { fontWeight: 600 } } }}><AntApp><BrowserRouter><AuthProvider><App /></AuthProvider></BrowserRouter></AntApp></ConfigProvider></React.StrictMode>,
);
