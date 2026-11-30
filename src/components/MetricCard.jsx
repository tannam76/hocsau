import { ArrowDownRight, ArrowUpRight } from 'lucide-react';

export default function MetricCard({ title, value, note, icon: Icon, tone, trend }) {
  return (
    <article className="metric-card">
      <div className="metric-top"><span>{title}</span><span className={`metric-icon ${tone}`}><Icon size={17} /></span></div>
      <div className="metric-value">{value}</div>
      <div className="metric-note">{trend === 'live' ? <span className="metric-live-note"><span className="live-dot" />{note}</span> : trend ? <><span className={`trend ${trend === 'down' ? 'trend-down' : ''}`}>{trend === 'down' ? <ArrowDownRight size={14} /> : <ArrowUpRight size={14} />}{note.split(' ')[0]}</span><span>{note.split(' ').slice(1).join(' ')}</span></> : <span>{note}</span>}</div>
    </article>
  );
}
