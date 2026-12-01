import { useEffect, useState } from 'react';
import { Alert, Button, Card, Descriptions, Empty, Select, Skeleton, Space, Table, Tag, Tooltip } from 'antd';
import { EnvironmentOutlined, ReloadOutlined, StarFilled } from '@ant-design/icons';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import { categoryName, clockLabel, dayLabel, durationLabel, money } from '../../shared/domain';
import { useWorld } from '../../shared/useWorld';
import { CategoryIllustration } from '../catalogue/ServiceCard';
import BookingModal from '../booking/BookingModal';

const availabilityText = { taken: 'Booked', yours: 'Your booking', clash: 'Clashes with your booking' };

function hoursText(hours) {
  const special = Object.entries(hours.by_weekday || {}).map(([day, range]) => `${day} ${range}`).join(', ');
  return `${hours.usual}${hours.closes_next_day ? ' (closes after midnight)' : ''}${special ? ` · ${special}` : ''}`;
}

export default function ShopPage() {
  const { vendorId } = useParams();
  const { api, user } = useAuth();
  const { world } = useWorld();
  const navigate = useNavigate();
  const location = useLocation();
  const [shop, setShop] = useState(null);
  const [error, setError] = useState('');
  const [date, setDate] = useState(location.state?.date || null);
  const [packageId, setPackageId] = useState('all');
  const [slots, setSlots] = useState(null);
  const [slotError, setSlotError] = useState('');
  const [reload, setReload] = useState(0);
  const [selected, setSelected] = useState(null);
  const [booking, setBooking] = useState(null);
  const day = date || world?.dates[0];

  useEffect(() => {
    const controller = new AbortController();
    setShop(null); setError('');
    api(`/catalogue/shops/${vendorId}`, { signal: controller.signal }).then(setShop)
      .catch(failure => { if (failure.name !== 'AbortError') setError(failure.message); });
    return () => controller.abort();
  }, [api, vendorId]);
  useEffect(() => {
    if (!day) return undefined;
    const controller = new AbortController();
    setSlots(null); setSlotError(''); setSelected(null);
    api(`/catalogue/shops/${vendorId}/slots?date=${day}`, { signal: controller.signal }).then(setSlots)
      .catch(failure => { if (failure.name !== 'AbortError') setSlotError(failure.message); });
    return () => controller.abort();
  }, [api, vendorId, day, user?.id, reload]);

  if (error) return <Card className="empty-card"><h1>Shop not available</h1><p className="muted">{error}</p><Link to="/browse"><Button type="primary">Browse services</Button></Link></Card>;
  if (!shop) return <Card><Skeleton active /></Card>;
  const shown = (slots || []).filter(slot => packageId === 'all' || slot.package_id === packageId);
  function book() {
    if (!user) { navigate('/login', { state: { from: location.pathname, returnState: { date: day } } }); return; }
    setBooking({ title: `Book ${categoryName(shop.category).toLowerCase()} at ${shop.name}`, slots: [selected], legs: [] });
  }
  return <>
    <div className="shop-gallery"><figure><CategoryIllustration category={shop.category} className="shop-hero-image" /></figure></div>
    <Card className="shop-summary">
      <div className="section-row"><Space wrap><Tag color="blue">{categoryName(shop.category)}</Tag><Tag><StarFilled className="review-star" /> {shop.mean_review.toFixed(2)} review score ({shop.review_basis})</Tag></Space><Link to={`/browse/services/category/${shop.category}`}>All {categoryName(shop.category).toLowerCase()} shops</Link></div>
      <h1>{shop.name}</h1>
      <p className="muted"><EnvironmentOutlined /> {shop.address}</p>
      <Descriptions column={{ xs: 1, md: 3 }} items={[
        { key: 'area', label: 'Area', children: shop.area },
        { key: 'distance', label: 'From central KL', children: `${shop.distance_from_kl_km.toFixed(1)} km` },
        { key: 'hours', label: `Opening hours (${shop.hours.basis})`, children: hoursText(shop.hours) },
      ]} />
      {shop.source_urls?.length > 0 && <p className="filter-help">Sources: {shop.source_urls.map((url, index) => <span key={url}>{index ? ', ' : ''}<a href={url} target="_blank" rel="noopener noreferrer">{new URL(url).hostname}</a></span>)}</p>}
    </Card>
    <Card className="shop-summary" title="Packages">
      <Table size="small" pagination={false} rowKey="package_id" dataSource={shop.packages} columns={[
        { title: 'Package', dataIndex: 'name' },
        { title: 'Duration', dataIndex: 'duration_minutes', render: durationLabel },
        { title: 'Price', dataIndex: 'price', render: money },
        { title: 'Price basis', dataIndex: 'price_basis', render: basis => <span className="muted">{basis.replaceAll('_', ' ')}</span> },
      ]} />
    </Card>
    <Card className="shop-times" title="Available times">
      <div className="two-fields">
        <div><label className="field-label" htmlFor="shop-day">Day</label><Select id="shop-day" className="shop-package-select" value={day} onChange={setDate} options={(world?.dates || []).map(value => ({ value, label: dayLabel(value) }))} /></div>
        <div><label className="field-label" htmlFor="shop-package">Package</label><Select id="shop-package" className="shop-package-select" value={packageId} onChange={value => { setPackageId(value); setSelected(null); }} options={[{ value: 'all', label: 'All packages' }, ...shop.packages.map(item => ({ value: item.package_id, label: `${item.name} · ${durationLabel(item.duration_minutes)}` }))]} /></div>
      </div>
      {slotError && <Alert showIcon type="error" title={slotError} action={<Button icon={<ReloadOutlined />} onClick={() => setReload(value => value + 1)}>Retry</Button>} />}
      {!slots && !slotError && <Skeleton active paragraph={{ rows: 2 }} />}
      {slots && !shown.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No times on this day." />}
      {shown.length > 0 && <div className="time-options">{shown.map(slot => {
        const free = slot.availability === 'available';
        const option = <Button key={slot.slot_id} className={`time-option time-${slot.availability}`} type={selected?.slot_id === slot.slot_id ? 'primary' : 'default'} disabled={!free} onClick={() => setSelected(slot)}>
          <span><strong>{clockLabel(slot.start)} – {clockLabel(slot.end)}</strong><small>{slot.package_name} · {money(slot.price)}</small>{!free && <small>{availabilityText[slot.availability]}</small>}</span>
        </Button>;
        return slot.clash_reason ? <Tooltip key={slot.slot_id} title={`This time ${slot.clash_reason}.`}>{option}</Tooltip> : option;
      })}</div>}
      {!user && <p className="filter-help">Log in to see which times clash with your bookings.</p>}
      <Button type="primary" disabled={!selected} onClick={book}>{user ? 'Book this time' : 'Log in to book'}</Button>
    </Card>
    <BookingModal booking={booking} onClose={() => setBooking(null)} onRejected={() => setReload(value => value + 1)} />
  </>;
}
