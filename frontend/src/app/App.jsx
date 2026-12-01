import { lazy, Suspense } from 'react';
import { Alert, Button, Card, Layout, Menu, Skeleton, Space } from 'antd';
import { ClockCircleOutlined, DownOutlined, LoginOutlined, LogoutOutlined, UserOutlined } from '@ant-design/icons';
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { useAuth } from '../features/auth/AuthProvider';
import { category, serviceGroups } from '../shared/domain';
import { useWorld } from '../shared/useWorld';
import HomePage from '../features/home/HomePage';

const AuthPage = lazy(() => import('../features/auth/AuthPage'));
const BookingsPage = lazy(() => import('../features/bookings/BookingsPage'));
const CategoryPage = lazy(() => import('../features/catalogue/CategoryPage'));
const RequestPage = lazy(() => import('../features/iars/RequestPage'));
const ShopPage = lazy(() => import('../features/shop/ShopPage'));

function CustomerOnly({ children }) {
  const { user, ready } = useAuth();
  const location = useLocation();
  if (!ready) return <Card><Skeleton active /></Card>;
  return user ? children : <Navigate to="/login" state={{ from: location.pathname }} replace />;
}

function DemoClock() {
  const { world, error } = useWorld();
  if (error) return <Alert type="error" showIcon title="The booking API is not running." description="Start it from the repo root: python -m uvicorn server.app:create_app --factory --port 8000" />;
  if (!world) return null;
  return <div className="demo-clock"><ClockCircleOutlined /> FYP2 demo world · Today is Tuesday 15 July 2025, 9:00 am (Malaysia) · Times can be booked from 16 to 29 July</div>;
}

export default function App() {
  const { user, expired, logout } = useAuth();
  const location = useLocation();
  const { pathname } = location;
  const categoryCode = pathname.startsWith('/browse/services/category/') ? pathname.split('/').pop() : null;
  const group = serviceGroups.find(item => pathname === `/browse/services/group/${item.value}` || (categoryCode && category(categoryCode) && item.categories.includes(categoryCode)));
  const selectedTab = pathname.startsWith('/bookings') ? '/bookings' : pathname.startsWith('/plan') ? '/plan' : group ? `/browse/services/group/${group.value}` : '/browse';
  const navigationItems = [
    { key: '/browse', label: <Link to="/browse">Browse Services</Link> },
    { key: 'service-categories', label: <span className="service-categories-label">Service categories <DownOutlined aria-hidden="true" /></span>, children: serviceGroups.map(item => {
      const route = `/browse/services/group/${item.value}`;
      return { key: route, label: <Link to={route}>{item.label}</Link> };
    }) },
    { key: '/plan', label: <Link to="/plan">Plan my day</Link> },
    { key: '/bookings', label: <Link to="/bookings">My Bookings</Link> },
  ];
  return <Layout className="app-layout"><Layout.Header className="site-header"><div className="header-inner"><Link className="brand" to="/browse"><span>EB</span>EasyBook</Link><Menu className="main-menu" mode="horizontal" triggerSubMenuAction="click" selectedKeys={[selectedTab]} items={navigationItems} /><Space className="account-actions">{user ? <><span className="user-name"><UserOutlined /> {user.full_name}</span><Button icon={<LogoutOutlined />} onClick={logout}>Log out</Button></> : <Link to="/login" state={{ from: pathname === '/login' ? '/browse' : pathname }}><Button icon={<LoginOutlined />}>Log in / Register</Button></Link>}</Space></div></Layout.Header>
    <Layout.Content><main className="main-content"><DemoClock />{expired && !user && <Alert type="warning" showIcon title="Your session has expired. Log in again to continue." />}
      <Suspense fallback={<Card><Skeleton active /></Card>}><Routes>
        <Route path="/" element={<Navigate to="/browse" replace />} />
        <Route path="/login" element={<AuthPage />} />
        <Route path="/browse" element={<HomePage />} />
        <Route path="/browse/services/group/:group" element={<CategoryPage />} />
        <Route path="/browse/services/category/:category" element={<CategoryPage />} />
        <Route path="/shops/:vendorId" element={<ShopPage />} />
        <Route path="/plan" element={<RequestPage />} />
        <Route path="/bookings" element={<CustomerOnly><BookingsPage /></CustomerOnly>} />
        <Route path="*" element={<Card className="empty-card"><h1>Page not found</h1><Link to="/browse"><Button type="primary">Browse services</Button></Link></Card>} />
      </Routes></Suspense></main></Layout.Content>
    <Layout.Footer className="site-footer"><div><Link className="brand" to="/browse"><span>EB</span>EasyBook</Link><p>A little time. A better day.</p></div><span>FYP2 IARS demo · Malaysia · Asia/Kuala_Lumpur</span></Layout.Footer></Layout>;
}
