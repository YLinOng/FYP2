import { useEffect, useState } from 'react';
import { Alert, Button, Card, Descriptions, Empty, Popconfirm, Skeleton, Space, Tabs, Tag } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import { categoryName, clockLabel, longDayLabel, money } from '../../shared/domain';
import PageHeading from '../../shared/PageHeading';

// Bookings made together share a reference; each appointment can still be cancelled on its own.
function groups(bookings) {
  const byReference = new Map();
  for (const booking of bookings) {
    if (!byReference.has(booking.reference)) byReference.set(booking.reference, []);
    byReference.get(booking.reference).push(booking);
  }
  return [...byReference.entries()].map(([reference, items]) => ({ reference, items }))
    .sort((left, right) => left.items[0].start.localeCompare(right.items[0].start));
}

export default function BookingsPage() {
  const { api } = useAuth();
  const location = useLocation();
  const [bookings, setBookings] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(true);
  const [reload, setReload] = useState(0);
  const [tab, setTab] = useState('upcoming');
  const [cancelling, setCancelling] = useState(null);
  const confirmation = location.state?.confirmation;

  useEffect(() => {
    const controller = new AbortController();
    setBusy(true); setError('');
    api('/bookings', { signal: controller.signal }).then(setBookings)
      .catch(failure => { if (failure.name !== 'AbortError') setError(failure.message); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [api, reload]);

  async function cancel(booking) {
    setCancelling(booking.id); setError('');
    try {
      const updated = await api(`/bookings/${booking.id}/cancel`, { method: 'POST' });
      setBookings(previous => previous.map(item => item.id === updated.id ? updated : item));
    } catch (failure) { setError(failure.message); }
    finally { setCancelling(null); }
  }
  const shown = groups((bookings || []).filter(item => (item.status === 'confirmed') === (tab === 'upcoming')));
  return <>
    <PageHeading eyebrow="ALL IN ONE PLACE" title="My bookings">Times are shown in Malaysia time. Your confirmed bookings never overlap, and each leaves time to drive to the next.</PageHeading>
    {confirmation && <Alert type="success" showIcon title={`Booking ${confirmation} confirmed.`} />}
    <div className="section-row"><h2>{tab === 'upcoming' ? 'Upcoming bookings' : 'Cancelled bookings'}</h2><Button icon={<ReloadOutlined />} loading={busy} onClick={() => setReload(value => value + 1)}>Refresh bookings</Button></div>
    <Tabs activeKey={tab} onChange={setTab} items={[{ key: 'upcoming', label: 'Upcoming' }, { key: 'cancelled', label: 'Cancelled' }]} />
    {error && <Alert showIcon type="error" title={error} action={<Button onClick={() => setReload(value => value + 1)}>Retry</Button>} />}
    {busy && !bookings && <Card><Skeleton active /></Card>}
    {bookings && !shown.length && <Card className="empty-card"><Empty description={tab === 'upcoming' ? 'You have no upcoming bookings.' : 'No cancelled bookings.'} />{tab === 'upcoming' && <Space><Link to="/plan"><Button type="primary">Plan my day</Button></Link><Link to="/browse"><Button>Browse services</Button></Link></Space>}</Card>}
    <div className="booking-grid">{shown.map(group => <Card key={group.reference} title={<Space wrap><Tag color={tab === 'upcoming' ? 'success' : 'default'}>{tab === 'upcoming' ? 'Confirmed' : 'Cancelled'}</Tag><span>{group.reference}</span></Space>} extra={<span className="muted">{longDayLabel(group.items[0].date)}</span>}>
      {group.items.map(booking => <div key={booking.id} className="booking-line">
        <Tag color="blue">{categoryName(booking.service)}</Tag>
        <h3>{booking.vendor_name}</h3><p className="muted">{booking.package_name} · {booking.area}</p>
        <Descriptions column={{ xs: 1, sm: 2 }} size="small" items={[
          { key: 'time', label: 'Time', children: `${clockLabel(booking.start)} – ${clockLabel(booking.end)}` },
          { key: 'price', label: 'Price', children: money(booking.price) },
        ]} />
        {booking.status === 'confirmed' && <Popconfirm title="Cancel this appointment?" description="The time becomes available to others again." okText="Cancel appointment" cancelText="Keep" onConfirm={() => cancel(booking)}><Button size="small" danger loading={cancelling === booking.id}>Cancel</Button></Popconfirm>}
      </div>)}
      {group.items.length > 1 && <div className="section-row"><strong>Total {money(group.items.reduce((sum, item) => sum + item.price, 0))}</strong></div>}
    </Card>)}</div>
  </>;
}
