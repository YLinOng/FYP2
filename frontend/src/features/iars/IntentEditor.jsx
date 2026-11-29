import { useEffect } from 'react';
import { Checkbox, Form, InputNumber, Modal, Select } from 'antd';
import { categories, categoryName, dayLabel } from '../../shared/domain';
import { clock12, splitTime, windowLabel } from './domain';

const times = Array.from({ length: 37 }, (_, index) => {
  const minutes = 6 * 60 + index * 30;
  const value = minutes === 1440 ? '24:00' : `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
  return { value, label: clock12(value) };
});

// Edits the saved intent directly; the server checks it the same way the engine's review gate does.
export default function IntentEditor({ open, intent, dates, busy, onCancel, onSave }) {
  const [form] = Form.useForm();
  const services = Form.useWatch('services', form) || [];
  const { whole, perService } = splitTime(intent?.time);
  useEffect(() => {
    if (!open) return;
    const ordered = intent?.order?.length > 1 ? [...intent.order, ...(intent.services || []).filter(item => !intent.order.includes(item))] : intent?.services || [];
    form.setFieldsValue({ services: ordered, date: intent?.date || undefined, start: whole?.start || whole?.after || undefined,
      end: whole?.end || whole?.before || undefined, keepOrder: intent?.order?.length > 1, budget: intent?.budget ?? null, distance: intent?.distance ?? null });
  }, [open, intent]);
  function save(values) {
    const time = Object.fromEntries(perService.map(item => [item.service, item.window]));
    if (values.start) time.start = values.start;
    if (values.end) time.end = values.end;
    onSave({ ...(intent?.shop ? { shop: intent.shop } : {}), services: values.services, date: values.date,
      time: Object.keys(time).length ? time : null, order: values.keepOrder && values.services.length > 1 ? values.services : null,
      budget: values.budget ?? null, distance: values.distance ?? null });
  }
  return <Modal title="Your booking requirements" open={open} onCancel={onCancel} okText="Find schedules" confirmLoading={busy} onOk={() => form.submit()} destroyOnHidden width={620}>
    <Form form={form} layout="vertical" requiredMark={false} onFinish={save} className="browse-edit-form">
      <Form.Item name="services" label="Services (up to 3, in the order you pick them)" rules={[{ required: true, message: 'Choose at least one service.' }]}>
        <Select mode="multiple" maxCount={3} options={categories.map(item => ({ value: item.value, label: item.label }))} />
      </Form.Item>
      <Form.Item name="date" label="Date" rules={[{ required: true, message: 'Choose a date.' }]}><Select options={(dates || []).map(value => ({ value, label: dayLabel(value) }))} /></Form.Item>
      <div className="two-fields">
        <Form.Item name="start" label="Earliest start"><Select allowClear placeholder="Opening" options={times.slice(0, -1)} /></Form.Item>
        <Form.Item name="end" label="Finish by" dependencies={['start']} rules={[({ getFieldValue }) => ({ validator: (_, value) => !value || !getFieldValue('start') || value > getFieldValue('start') ? Promise.resolve() : Promise.reject(new Error('Finish after the start.')) })]}><Select allowClear placeholder="Closing" options={times.slice(1)} /></Form.Item>
      </div>
      {perService.length > 0 && <p className="filter-help">Per-service times from your message are kept: {perService.map(item => `${item.service} ${windowLabel(item.window).toLowerCase()}`).join(', ')}.</p>}
      <Form.Item name="keepOrder" valuePropName="checked"><Checkbox disabled={services.length < 2}>Keep this order{services.length > 1 ? `: ${services.map(categoryName).join(' → ')}` : ''}</Checkbox></Form.Item>
      <div className="two-fields">
        <Form.Item name="budget" label="Total budget limit"><InputNumber min={0} step={10} prefix="RM" placeholder="No limit" /></Form.Item>
        <Form.Item name="distance" label="Max distance from central KL"><InputNumber min={1} step={1} suffix="km" placeholder="No limit" /></Form.Item>
      </div>
      {intent?.shop && <p className="filter-help">Shop from your message is kept: {intent.shop}.</p>}
    </Form>
  </Modal>;
}
