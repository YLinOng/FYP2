import { categoryName, dayLabel, money } from '../../shared/domain.js';

const WINDOW_KEYS = ['start', 'end', 'after', 'before'];

export function clock12(value) {
  if (!value) return '';
  if (value === '24:00') return 'midnight';
  const [hour, minute] = value.split(':').map(Number);
  return `${hour % 12 || 12}${minute ? `:${String(minute).padStart(2, '0')}` : ''} ${hour < 12 ? 'am' : 'pm'}`;
}

export function windowLabel(window) {
  if (!window) return 'Any time';
  const start = window.start || window.after;
  const end = window.end || window.before;
  if (start && end) return `${clock12(start)} – ${clock12(end)}`;
  if (start) return `From ${clock12(start)}`;
  if (end) return `Finish by ${clock12(end)}`;
  return 'Any time';
}

// The engine's time is either one whole-visit window or windows keyed by service.
export function splitTime(time) {
  if (!time) return { whole: null, perService: [] };
  const whole = WINDOW_KEYS.some(key => time[key]) ? Object.fromEntries(WINDOW_KEYS.filter(key => time[key]).map(key => [key, time[key]])) : null;
  const perService = Object.entries(time).filter(([key, value]) => !WINDOW_KEYS.includes(key) && value && typeof value === 'object')
    .map(([service, window]) => ({ service, window }));
  return { whole: whole || (time.whole_visit ?? null), perService: perService.filter(item => item.service !== 'whole_visit') };
}

export function requirementItems(intent) {
  const { whole, perService } = splitTime(intent.time);
  return [
    { key: 'date', label: 'Date (Malaysia)', children: intent.date ? dayLabel(intent.date) : 'Required — choose a date' },
    { key: 'time', label: 'Plan timing', children: windowLabel(whole) },
    ...perService.map(item => ({ key: `time-${item.service}`, label: `${categoryName(item.service[0].toUpperCase() + item.service.slice(1))} timing`, children: windowLabel(item.window) })),
    { key: 'order', label: 'Order', children: intent.order?.length > 1 ? intent.order.map(categoryName).join(' → ') : 'Any order' },
    { key: 'budget', label: 'Total budget limit', children: intent.budget == null ? 'Unspecified' : money(intent.budget) },
    { key: 'distance', label: 'Maximum distance from central Kuala Lumpur', children: intent.distance == null ? 'Unspecified' : `${intent.distance} km` },
    ...(intent.shop ? [{ key: 'shop', label: 'Shop', children: intent.shop }] : []),
  ];
}

export function hasIntent(intent) {
  return Boolean(intent && (intent.services?.length || intent.date));
}

export function poolSummary(summary) {
  return Object.entries(summary.pools).map(([service, pool]) => {
    const left = [pool.clash && `${pool.clash} clash with your bookings`, pool.taken && `${pool.taken} already booked`].filter(Boolean).join(', ');
    return `${categoryName(service)}: ${pool.checked} of ${pool.free} free times checked${left ? ` (${left})` : ''}`;
  }).join(' · ');
}
