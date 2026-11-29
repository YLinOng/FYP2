// The six research categories of the FYP2 world, keyed by the engine's service names.
export const categories = [
  { value: 'Hair', label: 'Hair Salon', word: 'haircut', image: '/images/hair.jpg' },
  { value: 'Nail', label: 'Nail Salon', word: 'manicure', image: '/images/nail.jpg' },
  { value: 'Facial', label: 'Facial / Skin Care', word: 'facial', image: '/images/facial.jpg' },
  { value: 'Badminton', label: 'Badminton Court', word: 'badminton', image: '/images/badminton.jpg' },
  { value: 'Gym', label: 'Gym / Fitness Session', word: 'gym', image: '/images/gym.jpg' },
  { value: 'Swimming', label: 'Swimming Pool', word: 'swimming', image: '/images/swimming.jpg' },
];
export const serviceGroups = [
  { value: 'beauty', label: 'Beauty', categories: ['Hair', 'Nail', 'Facial'] },
  { value: 'sports', label: 'Sports', categories: ['Badminton', 'Gym', 'Swimming'] },
];
export const category = code => categories.find(item => item.value === code);
export const categoryName = code => category(code)?.label || code;
export const categoryImage = code => category(code)?.image || '/images/hero.jpg';

export const money = value => new Intl.NumberFormat('en-MY', { style: 'currency', currency: 'MYR' }).format(Number(value));
export const durationLabel = minutes => minutes % 60 === 0 ? `${minutes / 60} ${minutes === 60 ? 'hour' : 'hours'}` : `${minutes} min`;
export const durationRange = values => values.length === 1 ? `${values[0]} min` : `${values[0]}–${values[values.length - 1]} min`;

// Every world time carries +08:00, so formatting in Asia/Kuala_Lumpur keeps the shop's clock.
const zone = { timeZone: 'Asia/Kuala_Lumpur' };
const clockFormat = new Intl.DateTimeFormat('en-MY', { ...zone, hour: 'numeric', minute: '2-digit', hour12: true });
const dateTimeFormat = new Intl.DateTimeFormat('en-MY', { ...zone, weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true });
const dayFormat = new Intl.DateTimeFormat('en-MY', { ...zone, weekday: 'short', day: 'numeric', month: 'short' });
const longDayFormat = new Intl.DateTimeFormat('en-MY', { ...zone, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });

export const clockLabel = iso => clockFormat.format(new Date(iso));
export const malaysiaTime = iso => dateTimeFormat.format(new Date(iso));
export const timeRange = (start, end) => `${clockLabel(start)} – ${clockLabel(end)}`;
// A bare YYYY-MM-DD is read as noon Malaysia time so the label never slips a day.
export const dayLabel = day => dayFormat.format(new Date(`${day}T12:00:00+08:00`));
export const longDayLabel = day => longDayFormat.format(new Date(`${day}T12:00:00+08:00`));

export const violationLabels = {
  'customer-overlap': 'Services overlap',
  'travel-buffer': 'Not enough travel time',
  budget: 'Over budget',
  distance: 'Too far from central KL',
};

export const conditionLabels = {
  A2: 'IARS grammar (A2)',
  A4: 'IARS grammar + Gemini fallback (A4)',
  form: 'Requirements form',
};
