import { Alert, Button, Card, Skeleton, Space } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { category as findCategory, categoryName, serviceGroups } from '../../shared/domain';
import PageHeading from '../../shared/PageHeading';
import ServiceCard from './ServiceCard';
import { useShops } from './useShops';

export default function CategoryPage() {
  const { group, category } = useParams();
  const navigate = useNavigate();
  const { shops, error, retry } = useShops();
  const definition = group ? serviceGroups.find(item => item.value === group)
    : findCategory(category) && { value: category, label: categoryName(category), categories: [category] };
  if (!definition) return <Card className="empty-card"><h1>Service category not found</h1><Link to="/browse"><Button type="primary">Browse services</Button></Link></Card>;
  const parent = serviceGroups.find(item => item.categories.some(code => definition.categories.includes(code)));
  const listed = (shops || []).filter(shop => definition.categories.includes(shop.category));
  return <>
    <PageHeading title={`${definition.label} services`}>Shop names, addresses and some hours and prices are public facts; reviews, other prices and slot times are generated for the FYP2 benchmark.</PageHeading>
    <Space wrap>{parent.categories.map(code => <Link key={code} to={`/browse/services/category/${code}`}><Button type={definition.categories.length === 1 && definition.categories[0] === code ? 'primary' : 'default'}>{categoryName(code)}</Button></Link>)}</Space>
    <div className="section-row"><h2>Service catalogue</h2>{shops && <span className="muted" role="status">{listed.length} {listed.length === 1 ? 'shop' : 'shops'}</span>}</div>
    {error && <Alert showIcon type="error" title="Shops could not be loaded." description={error} action={<Button icon={<ReloadOutlined />} onClick={retry}>Retry</Button>} />}
    {!shops && !error && <div className="shop-grid">{[1, 2, 3, 4].map(index => <Card key={index}><Skeleton active /></Card>)}</div>}
    {listed.length > 0 && <div className="shop-grid">{listed.map(shop => <ServiceCard key={shop.vendor_id} shop={shop} onOpen={() => navigate(`/shops/${shop.vendor_id}`)} />)}</div>}
  </>;
}
