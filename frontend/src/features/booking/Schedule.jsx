import { Card, Descriptions, Tag } from 'antd';
import { StarFilled } from '@ant-design/icons';
import { categoryName, clockLabel, dayLabel, money } from '../../shared/domain';
import { CategoryIllustration } from '../catalogue/ServiceCard';

export function legText(leg) {
  const drive = leg.travel_minutes ? `${leg.travel_minutes} min drive (${leg.distance_km.toFixed(1)} km)` : 'Same shop, no travel';
  return `${drive} · ${leg.gap_minutes} min between appointments`;
}

// One card per appointment in visit order, with the drive to the next one between them.
export default function Schedule({ slots, legs = [] }) {
  const total = slots.reduce((sum, slot) => sum + slot.price, 0);
  return <div className="schedule-details">
    {slots.map(slot => {
      const leg = legs.find(item => item.from_slot_id === slot.slot_id);
      return <div key={slot.slot_id}>
        <Card className="slot-card" size="small"><div className="schedule-slot-layout"><div className="schedule-slot-facts">
          <Tag color="blue">{categoryName(slot.service)}</Tag><h3>{slot.vendor_name}</h3><p>{slot.package_name} · {slot.area}</p>
          <Descriptions size="small" column={{ xs: 1, sm: 2 }} items={[
            { key: 'day', label: 'Day', children: dayLabel(slot.date) },
            { key: 'time', label: 'Time', children: `${clockLabel(slot.start)} – ${clockLabel(slot.end)}` },
            { key: 'price', label: 'Price', children: money(slot.price) },
            { key: 'review', label: 'Review score', children: <span className="review-score"><StarFilled /> {slot.review_score.toFixed(2)}</span> },
          ]} />
        </div><CategoryIllustration category={slot.service} className="schedule-thumbnail" /></div></Card>
        {leg && <p className="travel-leg">{legText(leg)}</p>}
      </div>;
    })}
    <div className="section-row"><strong>Total {money(total)}</strong></div>
  </div>;
}
