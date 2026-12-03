import { useState } from 'react';
import { Alert, Button, Modal, Space } from 'antd';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import Schedule from './Schedule';

// Confirms a plan or a single time. The server checks it again against your bookings and the
// shop's staff and resources inside one transaction, so a clash found here is never booked.
export default function BookingModal({ booking, onClose, onRejected }) {
  const { api } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  function close() { if (!busy) { setError(null); onClose(); } }
  async function confirm() {
    setBusy(true); setError(null);
    try {
      const saved = await api('/bookings', { method: 'POST', body: { slot_ids: booking.slots.map(slot => slot.slot_id), allow_short_travel: Boolean(booking.allowShortTravel) } });
      navigate('/bookings', { state: { confirmation: saved.reference } });
    } catch (failure) {
      setError({ message: failure.status === 409 ? 'This booking can’t be made.' : failure.message, problems: failure.body?.problems || [] });
      if (failure.status === 409) onRejected?.();
    } finally { setBusy(false); }
  }
  return <Modal title={booking?.title || 'Confirm booking'} open={Boolean(booking)} onCancel={close} closable={!busy} mask={{ closable: !busy }} keyboard={!busy} width={640} destroyOnHidden
    footer={<Space wrap><Button onClick={close} disabled={busy}>Back</Button><Button type="primary" loading={busy} disabled={Boolean(error)} onClick={confirm}>Confirm booking</Button></Space>}>
    {booking && <>
      <p className="filter-help">Before confirming, the server checks that no appointment overlaps a booking you hold and that you have time to drive between shops.</p>
      <Schedule slots={booking.slots} legs={booking.legs} />
      {error && <Alert type="error" showIcon title={error.message} description={error.problems.length ? <ul className="problem-list">{error.problems.map(problem => <li key={problem}>{problem}</li>)}</ul> : 'Refresh and choose another time.'} />}
    </>}
  </Modal>;
}
