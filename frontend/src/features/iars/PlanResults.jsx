import { useEffect, useState } from 'react';
import { Alert, Button, Card, Space, Tag } from 'antd';
import { money, violationLabels } from '../../shared/domain';
import Schedule from '../booking/Schedule';
import { poolSummary } from './domain';

function PlanCard({ plan, best, onBook }) {
  return <Card className="requirements-card plan-schedule">
    <div className="section-row"><Space wrap>{plan.rank && <Tag color={best ? 'blue' : 'default'}>{best ? 'Best match' : `Option ${plan.rank}`}</Tag>}
      {plan.violations.map(code => <Tag key={code} color="orange">{violationLabels[code] || code}</Tag>)}</Space>
      <span className="muted plan-metrics">{plan.utility != null && `Score ${plan.utility.toFixed(3)} · `}Review {plan.mean_review.toFixed(2)} · Travel {plan.total_travel_km.toFixed(1)} km</span></div>
    <Schedule slots={plan.slots} legs={plan.legs} />
    {onBook && <Button type="primary" onClick={() => onBook(plan)}>Book {plan.slots.length > 1 ? 'this plan' : 'this time'} · {money(plan.total_price)}</Button>}
  </Card>;
}

export default function PlanResults({ result, onBook }) {
  const [visible, setVisible] = useState(6);
  useEffect(() => setVisible(6), [result]);
  if (result?.status !== 'ready') return null;
  const { summary, plans, near_misses: misses } = result;
  return <>
    <p className="filter-help">{summary.evaluated > 0 && `Checked ${summary.evaluated} schedules from at most ${summary.cap_per_service} times per service, spread over your window. `}{poolSummary(summary)}.{summary.evaluated > 0 && ' Suitable schedules are ranked by review score (60%) and travel distance (40%).'}</p>
    {summary.clash_notes.length > 0 && <Alert showIcon type="info" title="Some times were left out because of your bookings" description={<ul className="problem-list">{summary.clash_notes.map(note => <li key={note}>A time that {note}.</li>)}</ul>} />}
    {plans.length > 0 && <><div className="section-row"><h2>Suitable schedules</h2><span className="muted">{summary.feasible} fit every requirement</span></div>
      {plans.slice(0, visible).map((plan, index) => <PlanCard key={plan.plan_id} plan={plan} best={index === 0} onBook={onBook} />)}
      {plans.length > visible && <div className="load-more"><Button onClick={() => setVisible(value => value + 6)}>More schedules</Button></div>}</>}
    {!plans.length && <>
      <Alert type="warning" showIcon title="No complete schedule matches your exact requirements." description={misses.length ? 'The closest schedules below each break a requirement, so they can’t be booked. Edit your requirements to find one that fits.' : 'Try a different date or time window, or browse a shop’s timetable.'} />
      {misses.length > 0 && <><div className="section-row"><h2>Closest schedules</h2></div>{misses.map(plan => <PlanCard key={plan.plan_id} plan={plan} />)}</>}
    </>}
  </>;
}
