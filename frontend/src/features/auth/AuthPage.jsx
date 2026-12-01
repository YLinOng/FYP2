import { useState } from 'react';
import { Alert, Button, Card, Form, Input, Tabs, Typography } from 'antd';
import { ArrowRightOutlined, LockOutlined, MailOutlined, UserOutlined } from '@ant-design/icons';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from './AuthProvider';

export default function AuthPage() {
  const { user, api, login } = useAuth();
  const [mode, setMode] = useState('login');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [registered, setRegistered] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const returnTo = location.state?.from || '/browse';
  const returnState = location.state?.returnState || null;
  if (user) return <Navigate to={returnTo} state={returnState} replace />;
  async function submit(values) {
    setBusy(true); setError('');
    try {
      if (mode === 'register') {
        await api('/accounts/register', { method: 'POST', body: { email: values.email.trim(), password: values.password, full_name: values.full_name.trim(), phone_number: values.phone_number?.trim() || null } });
        await login(values);
        setRegistered(true);
      } else await login(values);
      navigate(returnTo, { replace: true, state: returnState });
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  }
  return <div className="auth-grid">
    <section className="auth-story"><span className="eyebrow">YOUR DAY, TOGETHER</span><h1>A little less planning.<br />A little more living.</h1><p>Find local services and bring your appointments together in one place.</p><div className="story-note"><LockOutlined /> Your bookings never overlap: every new booking is checked against the ones you already have.</div></section>
    <Card className="auth-card"><Typography.Title level={2}>{mode === 'login' ? 'Welcome back' : 'Create your account'}</Typography.Title><p className="muted">Your next good day starts here.</p>
      <Tabs activeKey={mode} onChange={key => { setMode(key); setError(''); }} items={[{ key: 'login', label: 'Log in' }, { key: 'register', label: 'Register' }]} />
      {registered && <Alert type="success" showIcon title="Account created." />}
      {error && <Alert type="error" showIcon title={error} role="alert" />}
      <Form layout="vertical" onFinish={submit} disabled={busy} key={mode} requiredMark={false}>
        {mode === 'register' && <Form.Item name="full_name" label="Full name" rules={[{ required: true, whitespace: true, message: 'Enter your full name.' }, { max: 150 }]}><Input prefix={<UserOutlined />} autoComplete="name" /></Form.Item>}
        <Form.Item name="email" label="Email" rules={[{ required: true, message: 'Enter your email.' }, { type: 'email', message: 'Enter a valid email address.' }]}><Input prefix={<MailOutlined />} autoComplete="email" /></Form.Item>
        <Form.Item name="password" label="Password" rules={[{ required: true, message: 'Enter your password.' }, ...(mode === 'register' ? [{ min: 8, max: 72, message: 'Use 8–72 characters.' }] : [])]}><Input.Password prefix={<LockOutlined />} autoComplete={mode === 'register' ? 'new-password' : 'current-password'} /></Form.Item>
        {mode === 'register' && <><Form.Item name="confirm" label="Confirm password" dependencies={['password']} rules={[{ required: true, message: 'Confirm your password.' }, ({ getFieldValue }) => ({ validator: (_, value) => value === getFieldValue('password') ? Promise.resolve() : Promise.reject(new Error('Passwords must match.')) })]}><Input.Password autoComplete="new-password" /></Form.Item><Form.Item name="phone_number" label="Phone number (optional)" rules={[{ max: 30 }]}><Input autoComplete="tel" /></Form.Item></>}
        <Button block type="primary" htmlType="submit" loading={busy} icon={<ArrowRightOutlined />}>{mode === 'login' ? 'Log in' : 'Create account'}</Button>
      </Form>
    </Card>
  </div>;
}
