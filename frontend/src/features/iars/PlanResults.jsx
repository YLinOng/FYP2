import { useEffect, useState } from 'react';
import { Alert, App, Button, Card, Space, Tag } from 'antd';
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

// Times left out of the search, grouped under the booking they clash with.
function ClashAlert({ groups, more }) {
  const single = groups.length === 1;
  const title = single ? `Some times clash with your ${groups[0].service.toLowerCase()} booking` : 'Some times clash with your bookings';
  return <Alert showIcon type="info" title={title} description={<>
    {groups.map(group => <div key={group.booking} className="clash-group">
      <p className="muted clash-booking">{single ? group.booking : `${group.service}: ${group.booking}`}</p>
      <ul className="problem-list">{group.items.map(item => <li key={item}>{item}</li>)}</ul>
    </div>)}
    {more > 0 && <p className="muted clash-more">and {more} more</p>}
  </>} />;
}

// A plan that breaks only these can still be booked after a warning (a short drive is sent to the
// server as allow_short_travel). Overlapping services can't be attended, and the server refuses them.
const SOFT_VIOLATIONS = new Set(['budget', 'distance', 'travel-buffer']);
const bookableAnyway = plan => plan.violations.length > 0 && plan.violations.every(code => SOFT_VIOLATIONS.has(code));

export default function PlanResults({ result, onBook }) {
  const { modal } = App.useApp();
  const [visible, setVisible] = useState(6);
  const confirmBook = plan => modal.confirm({
    title: 'This schedule breaks your requirements',
    content: <>
      <p>It doesn’t meet:</p>
      <ul className="problem-list">{plan.violations.map(code => <li key={code}>{violationLabels[code] || code}</li>)}</ul>
      <p>Do you still want to book it?</p>
    </>,
    okText: 'Book anyway',
    cancelText: 'Go back',
    onOk: () => onBook(plan),
  });
  useEffect(() => setVisible(6), [result]);
  if (result?.status !== 'ready') return null;
  const { summary, plans, near_misses: misses } = result;
  const shown = [...plans, ...misses];
  return <>
    <p className="filter-help">{summary.evaluated > 0 && `Checked ${summary.evaluated} schedules from at most ${summary.cap_per_service} times per service, spread over your window. `}{poolSummary(summary)}.{summary.evaluated > 0 && ' Suitable schedules are ranked by review score (60%) and travel distance (40%).'}</p>
    {summary.clash_groups.length > 0 && <ClashAlert groups={summary.clash_groups} more={summary.clash_more} />}
    {!plans.length && <Alert type="warning" showIcon title="No complete schedule matches your exact requirements." description={misses.length ? 'The closest schedules below each break a requirement. You can still book one whose services don’t overlap, or edit your requirements to find one that fits.' : 'Try a different date or time window, or browse a shop’s timetable.'} />}
    {shown.length > 0 && <div className="section-row"><h2>{plans.length ? 'Suitable schedules' : 'Closest schedules'}</h2>{plans.length > 0 && <span className="muted">{summary.feasible} fit every requirement{misses.length > 0 && ', followed by the closest that break one'}</span>}</div>}
    {shown.slice(0, visible).map((plan, index) => plan.violations.length
      ? <PlanCard key={plan.plan_id} plan={plan} onBook={onBook && bookableAnyway(plan) ? confirmBook : undefined} />
      : <PlanCard key={plan.plan_id} plan={plan} best={index === 0} onBook={onBook} />)}
    {shown.length > visible && <div className="load-more"><Button onClick={() => setVisible(value => value + 6)}>More schedules</Button></div>}
  </>;
}
