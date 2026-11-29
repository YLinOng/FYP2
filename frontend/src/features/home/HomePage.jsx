import { useState } from 'react';
import { Alert, Button, Card, Input, Skeleton } from 'antd';
import { ArrowRightOutlined, CalendarOutlined, CheckCircleOutlined, EnvironmentOutlined, HeartOutlined, InfoCircleOutlined, ReloadOutlined, ScissorOutlined, SearchOutlined, SkinOutlined, SmileOutlined, ThunderboltOutlined, TrophyOutlined } from '@ant-design/icons';
import { Link, useNavigate } from 'react-router-dom';
import { categories, serviceGroups } from '../../shared/domain';
import ServiceCard from '../catalogue/ServiceCard';
import { useShops } from '../catalogue/useShops';

const categoryIcons = { Hair: ScissorOutlined, Nail: HeartOutlined, Facial: SkinOutlined, Badminton: TrophyOutlined, Gym: ThunderboltOutlined, Swimming: SmileOutlined };
const example = 'Manicure then badminton tomorrow between 2pm and 6pm under RM120';

function ServiceSuggestions() {
  const navigate = useNavigate();
  const { shops, error, retry } = useShops();
  return <section className="service-suggestions" aria-labelledby="service-suggestions-title">
    <div className="suggestions-heading"><div><span className="eyebrow">A LITTLE INSPIRATION</span><h2 id="service-suggestions-title">Service suggestions</h2><p>Real Klang Valley shops in the FYP2 world, best reviewed first. Select one to check its times.</p></div></div>
    {error && <Alert showIcon type="info" title="Service suggestions are currently unavailable." description={error} action={<Button icon={<ReloadOutlined />} onClick={retry}>Retry</Button>} />}
    {serviceGroups.map(group => {
      const groupShops = (shops || []).filter(shop => group.categories.includes(shop.category)).slice(0, 8);
      return <section key={group.value} className="suggestion-group" aria-labelledby={`suggestion-group-${group.value}`}>
        <div className="suggestion-group-heading"><h3 id={`suggestion-group-${group.value}`}>{group.label}</h3><Link className="suggestion-see-more" to={`/browse/services/group/${group.value}`}>See more <ArrowRightOutlined aria-hidden="true" /></Link></div>
        {!shops && !error ? <div className="suggestion-loading" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>{[1, 2, 3, 4].map(index => <Card key={index}><Skeleton active /></Card>)}</div>
          : <div className="suggestion-scroller" role="region" aria-label={`${group.label} suggestions`} tabIndex={0}>{groupShops.map(shop => <div key={shop.vendor_id} className="suggestion-slide"><ServiceCard shop={shop} onOpen={() => navigate(`/shops/${shop.vendor_id}`)} /></div>)}</div>}
      </section>;
    })}
  </section>;
}

export default function HomePage() {
  const [request, setRequest] = useState('');
  const navigate = useNavigate();
  function submit(event) {
    event.preventDefault();
    if (request.trim()) navigate('/plan', { state: { request: request.trim() } });
  }
  return <>
    <section className="home-hero"><div className="hero-copy"><span className="eyebrow"><i /> LOCAL SERVICES. MORE POSSIBILITIES.</span><h1>What would you<br />like to <em>book?</em></h1><p>A fresh look, a good game, a little you-time.<br />Bring your plans together, one request at a time.</p><p className="hero-footnote"><b>EB</b> Good days start with a little time for you.</p><Link to="/browse/services/group/beauty" className="hero-preview">Explore available services <ArrowRightOutlined /></Link></div>
      <div className="hero-photo"><img src="/images/hero.jpg" alt="Illustrative rooftop pool overlooking Kuala Lumpur" fetchPriority="high" /><div className="photo-label">Illustrative service setting</div><div className="photo-location"><EnvironmentOutlined /> A little closer to your next good day</div><div className="photo-note"><span><CalendarOutlined /></span><div><strong>Your day, together.</strong><p>Up to three services in one plan</p></div><CheckCircleOutlined /></div></div></section>
    <form className="hero-search" onSubmit={submit}><span className="search-symbol"><SearchOutlined /></span><div><label htmlFor="home-request">MAKE A LITTLE TIME FOR YOU</label><Input id="home-request" variant="borderless" value={request} onChange={event => setRequest(event.target.value)} maxLength={2000} placeholder="Describe your booking request…" /></div><InfoCircleOutlined className="search-info" title="Include the service, the day and any time, budget or distance limit." /><Button htmlType="submit" size="large" type={request.trim() ? 'primary' : 'default'} disabled={!request.trim()} icon={<ArrowRightOutlined />}>Find plans</Button></form>
    <div className="search-caption"><span>Try: <Button type="link" onClick={() => setRequest(example)}>“{example}”</Button></span><span><CheckCircleOutlined /> You review. You decide.</span></div>
    <div className="section-row category-heading"><h2>A little something for every day</h2><span className="muted">Explore {categories.length} service categories</span></div>
    <div className="category-grid category-grid-six">{categories.map((item, index) => { const Icon = categoryIcons[item.value]; return <Link key={item.value} to={`/browse/services/category/${item.value}`}><Card hoverable><span className={`category-symbol category-${index}`} aria-hidden="true"><Icon /></span><strong>{item.label}</strong></Card></Link>; })}</div>
    <ServiceSuggestions />
    <section className="browse-intro"><h2>A good day is closer than you think.</h2><p>Describe what you have in mind and the planner checks every combination of free times, travel between shops, your budget and distance, and the bookings you already hold. Or choose a category above to browse shops and pick a time yourself.</p></section>
    <Card className="home-callout"><div><span className="eyebrow">EB</span><h2>Less back-and-forth.<br />More looking forward.</h2><p>A simpler way to bring your plans together.</p></div><div className="how-it-works">{[{ title: 'Tell us what you have in mind', text: 'Services, day, time window, budget and distance, in your own words.' }, { title: 'Find your options', text: 'Compare complete schedules that fit every requirement.' }, { title: 'Review and book', text: 'Book the whole plan at once. It never overlaps a booking you already have.' }].map((item, index) => <div key={item.title}><span>0{index + 1}</span><div><strong>{item.title}</strong><p>{item.text}</p></div></div>)}</div></Card>
  </>;
}
