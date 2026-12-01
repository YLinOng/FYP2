import { Card, Tag } from 'antd';
import { ClockCircleOutlined, EnvironmentOutlined, StarFilled } from '@ant-design/icons';
import { categoryImage, categoryName, durationRange, money } from '../../shared/domain';

// The world has no shop photos, so every card uses its category illustration and says so.
export function CategoryIllustration({ category, className = '', children }) {
  return <div className={`suggestion-visual ${className}`}>
    <img src={categoryImage(category)} alt={`${categoryName(category)} illustration`} loading="lazy" decoding="async" />
    {children}
    <span className="suggestion-image-label">Category illustration</span>
  </div>;
}

export default function ServiceCard({ shop, onOpen }) {
  return <Card className="suggestion-card" hoverable role="button" tabIndex={0} aria-label={`View ${shop.name}`}
    onClick={onOpen} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onOpen(); } }}
    cover={<CategoryIllustration category={shop.category}>
      <div className="suggestion-badges"><Tag>{categoryName(shop.category)}</Tag><Tag><ClockCircleOutlined /> {durationRange(shop.durations)}</Tag></div>
    </CategoryIllustration>}>
    <h3 title={shop.name}>{shop.name}</h3>
    <p className="suggestion-location" title={shop.address}><EnvironmentOutlined /> {shop.area} · {shop.distance_from_kl_km.toFixed(1)} km from central KL</p>
    <div className="suggestion-details"><strong>from {money(shop.from_price)}</strong><span className="review-score"><StarFilled /> {shop.mean_review.toFixed(1)}</span></div>
  </Card>;
}
