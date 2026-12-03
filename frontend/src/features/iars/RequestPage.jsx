import { useEffect, useRef, useState } from 'react';
import { Alert, Avatar, Button, Card, Descriptions, Empty, Form, Input, Skeleton, Space, Switch, Tag, Tooltip } from 'antd';
import { EditOutlined, SendOutlined, UserOutlined } from '@ant-design/icons';
import { useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import { categoryName, conditionLabels } from '../../shared/domain';
import { useWorld } from '../../shared/useWorld';
import BookingModal from '../booking/BookingModal';
import IntentEditor from './IntentEditor';
import PlanResults from './PlanResults';
import { hasIntent, requirementItems } from './domain';

let turnId = 0;
const nextId = () => `turn-${Date.now()}-${++turnId}`;

// The conversation is kept in sessionStorage per account, so leaving the page and coming back (or
// reloading) restores it. It is cleared when the tab closes, like the login token.
const SAVED_KEY = 'easybook.plan';
const ownerOf = user => String(user?.id ?? user?.email ?? '');
function readSaved(user) {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(SAVED_KEY) || 'null');
    return saved && saved.owner === ownerOf(user) ? saved : null;
  } catch { return null; }
}
function writeSaved(value) {
  try { window.sessionStorage.setItem(SAVED_KEY, JSON.stringify(value)); } catch { /* memory only */ }
}

export default function RequestPage() {
  const { api, user, ready } = useAuth();
  const { world } = useWorld();
  const location = useLocation();
  const navigate = useNavigate();
  const [draft, setDraft] = useState(() => typeof location.state?.request === 'string' ? location.state.request : '');
  const [turns, setTurns] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [booking, setBooking] = useState(null);
  const [useFallback, setUseFallback] = useState(false);
  const log = useRef(null);
  const input = useRef(null);
  const started = useRef(false);
  const generation = useRef(0);
  const restored = useRef(false);

  // Restore this account's conversation once the account is known, unless a new request arrived
  // from the home page.
  useEffect(() => {
    if (restored.current || !ready) return;
    restored.current = true;
    if (!user || location.state?.request) return;
    const saved = readSaved(user);
    if (!saved) return;
    setTurns(saved.turns || []); setResult(saved.result || null);
    setDraft(saved.draft || ''); setUseFallback(Boolean(saved.useFallback));
  }, [ready, user]);
  useEffect(() => {
    if (restored.current && user) writeSaved({ owner: ownerOf(user), turns, result, draft, useFallback });
  }, [user, turns, result, draft, useFallback]);

  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [turns]);
  // A request typed on the home page runs once the account is known.
  useEffect(() => {
    if (started.current || !ready || !user || !draft.trim() || !location.state?.request) return;
    started.current = true;
    send(draft.trim());
    navigate(location.pathname, { replace: true, state: null });
  }, [ready, user]);

  async function run(call, label) {
    const current = ++generation.current;
    setBusy(true); setError('');
    if (label) setTurns(previous => [...previous, { id: nextId(), role: 'you', ...label }]);
    try {
      const outcome = await call();
      if (current !== generation.current) return;
      setResult(outcome);
      setTurns(previous => [...previous, { id: nextId(), role: 'planner', reply: outcome.reply, condition: outcome.condition, note: outcome.fallback_note }]);
    } catch (failure) { if (current === generation.current) setError(failure.message); }
    finally { if (current === generation.current) setBusy(false); }
  }
  function send(text = draft.trim()) {
    if (!text || busy) return;
    if (!user) { logIn(); return; }
    const previous = hasIntent(result?.intent) ? result.intent : null;
    setDraft('');
    run(() => api('/iars/requests', { method: 'POST', body: { text, previous_intent: previous, use_fallback: useFallback } }), { text });
  }
  function search(intent, label = 'Updated booking requirements with the form.') {
    setEditing(false);
    run(() => api('/iars/search', { method: 'POST', body: { intent } }), { text: label, kind: 'form' });
  }
  function quickReply(choice) {
    if (choice.action === 'edit') setEditing(true);
    else if (choice.action === 'search') search(result.intent, 'Search for a single booking.');
    else send(choice.text);
  }
  function newRequest() {
    ++generation.current;
    setTurns([]); setResult(null); setDraft(''); setError(''); setBusy(false);
    input.current?.focus();
  }
  function logIn() {
    navigate('/login', { state: { from: '/plan', returnState: { request: draft.trim() } } });
  }
  const intent = result?.intent;
  const lastPlanner = [...turns].reverse().find(turn => turn.role === 'planner');
  const fallbackSwitch = <Space className="fallback-toggle"><Switch size="small" checked={useFallback && Boolean(world?.fallback_available)} disabled={!world?.fallback_available || busy} onChange={setUseFallback} /><span>Gemini fallback (A4) for new requests</span></Space>;

  return <>
    <div className="assistant-grid browse-workspace">
      <Card className="conversation-card" extra={<Button onClick={newRequest} disabled={busy || !turns.length}>New request</Button>} title={<Space><Avatar>EB</Avatar><div>Your booking request<p className="conversation-subtitle">Services, timing and preferences together</p></div></Space>}>
        <div className="browse-conversation" ref={log} role="log" aria-label="Booking conversation" aria-live="polite">{turns.map(turn => turn.role === 'you'
          ? <div key={turn.id} className="chat-entry you"><Avatar icon={<UserOutlined />} /><div><span className="chat-label">{turn.kind === 'form' ? 'You · updated requirements' : 'You'}</span><div className="chat-bubble">{turn.text}</div></div></div>
          : <div key={turn.id} className="chat-entry"><Avatar>EB</Avatar><div><span className="chat-label">Booking planner · {conditionLabels[turn.condition] || turn.condition}</span><div className="chat-bubble">{turn.reply.message}</div>
            {turn === lastPlanner && turn.reply.quick_replies?.length > 0 && <Space wrap className="quick-replies">{turn.reply.quick_replies.map(choice => <Button key={choice.label} disabled={busy} onClick={() => quickReply(choice)}>{choice.label}</Button>)}</Space>}
            {turn.note && <p className="filter-help">{turn.note}</p>}
          </div></div>)}
          {busy && <div className="chat-entry"><Avatar>EB</Avatar><div><span className="chat-label">Booking planner</span><div className="chat-bubble">Checking schedules…</div></div></div>}
        </div>
        {!turns.length && <p className="filter-help">Try “Manicure then badminton tomorrow between 2pm and 6pm under RM120”. Include the date; no date is assumed. Today is Tue 15 Jul 2025 and times can be booked from 16 to 29 July.</p>}
        {turns.length > 0 && <p className="filter-help">Replies update the current request. Use New request to start over.</p>}
        <Form layout="vertical" requiredMark={false} onFinish={() => send()}>
          <Form.Item label="Your booking request"><div className="request-input-row"><Input.TextArea ref={input} aria-label="Your booking request" value={draft} onChange={event => setDraft(event.target.value)} disabled={busy} rows={1} maxLength={2000} placeholder={result ? 'Answer the question or update your plan…' : 'Describe your booking request…'} onPressEnter={event => { if (!event.shiftKey) { event.preventDefault(); send(); } }} /><Button type="primary" htmlType="submit" aria-label={user ? 'Send message' : 'Log in to find plans'} title={user ? 'Send message' : 'Log in to find plans'} icon={<SendOutlined />} loading={busy} disabled={!draft.trim()} /></div></Form.Item>
        </Form>
        <Tooltip title={world?.fallback_available ? 'A4 asks Gemini to fill fields the grammar parser could not settle. Off: A2, grammar only.' : 'Set GEMINI_API_KEY in .env to enable the A4 fallback.'}>{fallbackSwitch}</Tooltip>
      </Card>
      <div className="assistant-right">
        {ready && !user && <Card className="requirements-card"><h2>Keep your request and continue</h2><p>Log in to find schedules for your account. Plans never overlap your existing bookings and always leave time to travel between shops.</p><Button type="primary" onClick={logIn}>Log in / Register</Button></Card>}
        {user && <Card className="requirements-card" title={<><span className="eyebrow">WHAT WE UNDERSTOOD</span><span>Your booking requirements</span></>} extra={result && result.status !== 'out_of_scope' && <Button type="text" icon={<EditOutlined />} onClick={() => setEditing(true)} disabled={busy}>{result.status === 'clarification' ? 'Complete details' : 'Edit'}</Button>}>
          {!hasIntent(intent) ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={busy ? 'Understanding your request…' : result?.status === 'out_of_scope' ? 'That request is outside the six services.' : 'Enter a request to begin.'} /> : <>
            {intent.services?.length > 0 && <Space wrap>{intent.services.map(service => <Tag color="blue" key={service}>{categoryName(service)}</Tag>)}</Space>}
            <Descriptions column={1} items={requirementItems(intent)} />
            {result.status_reason && result.status === 'clarification' && <p className="requirements-note">Search paused. Engine status reason: <code>{result.status_reason.replaceAll(';', ' · ')}</code></p>}
          </>}
        </Card>}
        {error && <Alert showIcon type="error" title={error} />}
        {busy && <Card><Skeleton active /></Card>}
        {!busy && <PlanResults result={result} onBook={plan => setBooking({ title: 'Confirm your schedule', slots: plan.slots, legs: plan.legs, allowShortTravel: plan.violations.includes('travel-buffer') })} />}
      </div>
    </div>
    <IntentEditor open={editing} intent={intent} dates={world?.dates} busy={busy} onCancel={() => setEditing(false)} onSave={value => search(value)} />
    <BookingModal booking={booking} onClose={() => setBooking(null)} onRejected={() => result && hasIntent(result.intent) && result.status === 'ready' && search(result.intent, 'Refresh schedules after a booking clash.')} />
  </>;
}
