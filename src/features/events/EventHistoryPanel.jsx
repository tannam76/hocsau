import {
  Check, ChevronLeft, ChevronRight, Download, Ellipsis, Filter, Image as ImageIcon, Play, Search, ShieldCheck, SlidersHorizontal,
  TrafficCone, X,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch, apiMediaUrl } from '../../api.js';

const PAGE_SIZE = 25;
const REVIEW_LABELS = { pending: 'Chờ rà soát', confirmed: 'Đã xác nhận', rejected: 'Đã bác bỏ' };

function useDebouncedValue(value, delayMs) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

// Bảng lịch sử sự kiện: lọc + phân trang phía server (/api/events) và rà soát từng sự kiện.
export default function EventHistoryPanel({
  refreshKey, eventTypes, reviewSummary, onOpenVideo, onExportExcel, onNotice, onReviewed,
}) {
  const [typeFilter, setTypeFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [data, setData] = useState({ items: [], total: 0, pages: 0 });
  const [loading, setLoading] = useState(false);
  const [reviewingId, setReviewingId] = useState(null);
  const query = useDebouncedValue(search.trim(), 300);

  useEffect(() => { setPage(1); }, [typeFilter, statusFilter, query]);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams({ page: String(page), size: String(PAGE_SIZE) });
    if (typeFilter) params.set('type', typeFilter);
    if (statusFilter) params.set('status', statusFilter);
    if (query) params.set('q', query);
    setLoading(true);
    apiFetch(`/api/events?${params}`)
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Không thể tải lịch sử sự kiện.');
        if (active) setData(result);
      })
      .catch((error) => { if (active) onNotice(error instanceof Error ? error.message : 'Không thể tải lịch sử sự kiện.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
    // onNotice cố ý không nằm trong deps: chỉ tải lại khi bộ lọc/trang/dữ liệu đổi.
  }, [page, typeFilter, statusFilter, query, refreshKey]);

  async function review(item, reviewStatus) {
    if (reviewingId !== null) return;
    const nextStatus = item.review_status === reviewStatus ? 'pending' : reviewStatus;
    setReviewingId(item.event_id);
    try {
      const response = await apiFetch(`/api/events/${item.event_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ review_status: nextStatus, reviewer_note: item.reviewer_note || null }),
      });
      const updated = await response.json();
      if (!response.ok) throw new Error(updated.detail || 'Không thể cập nhật trạng thái rà soát.');
      setData((current) => ({
        ...current,
        items: statusFilter && updated.review_status !== statusFilter
          ? current.items.filter((event) => event.event_id !== item.event_id)
          : current.items.map((event) => (event.event_id === item.event_id ? updated : event)),
      }));
      onReviewed?.();
    } catch (error) {
      onNotice(error instanceof Error ? error.message : 'Không thể cập nhật trạng thái rà soát.');
    } finally {
      setReviewingId(null);
    }
  }

  const { items, total, pages } = data;
  return (
    <section className="panel violations-panel" id="event-history">
      <div className="table-heading">
        <div><h2>Lịch sử sự kiện</h2><p>Sự kiện live và video phân tích đã lưu</p></div>
        <div className="table-tools">
          <label className="search-box"><Search size={16} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Tìm camera, loại xe..." aria-label="Tìm kiếm sự kiện" />{search && <button aria-label="Xóa tìm kiếm" onClick={() => setSearch('')}><X size={14} /></button>}</label>
          <label className="filter-box"><Filter size={15} /><select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)} aria-label="Lọc loại sự kiện"><option value="">Tất cả sự kiện</option>{eventTypes.map((type) => <option key={type} value={type}>{type}</option>)}</select><SlidersHorizontal size={14} /></label>
          <label className="filter-box"><ShieldCheck size={15} /><select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)} aria-label="Lọc trạng thái rà soát"><option value="">Mọi trạng thái</option><option value="pending">Chờ rà soát</option><option value="confirmed">Đã xác nhận</option><option value="rejected">Đã bác bỏ</option></select></label>
        </div>
      </div>
      <div className="table-scroll">
        <table>
          <thead><tr><th>MÃ SỰ KIỆN</th><th>PHƯƠNG TIỆN</th><th>LOẠI SỰ KIỆN</th><th>VIDEO</th><th>THỜI GIAN</th><th>RÀ SOÁT</th><th></th></tr></thead>
          <tbody>{items.map((item) => (
            <tr key={item.event_id}>
              <td className="event-id">{item.id}</td>
              <td><span className="vehicle-cell"><span className={`vehicle-mark ${item.color}`}><TrafficCone size={14} /></span>{item.vehicle}</span></td>
              <td><span className={`violation-pill ${item.color}`}><span />{item.type}</span></td>
              <td className="camera-cell"><button type="button" className="video-link" disabled={!item.video_url} title={item.video_url ? 'Mở video tại thời điểm sự kiện' : 'Video không còn trong thư mục lưu trữ'} onClick={() => onOpenVideo(item)}>{item.camera} {item.video_url && <Play size={12} />}</button>{item.evidence_url && <a className="evidence-link" href={apiMediaUrl(item.evidence_url)} target="_blank" rel="noreferrer" title="Mở ảnh bằng chứng (khung hình có box đỏ)"><ImageIcon size={12} /> Ảnh</a>}</td>
              <td className="time-cell">{item.time}</td>
              <td className="review-cell">
                <span className={`review-status review-${item.review_status}`}>{REVIEW_LABELS[item.review_status] || item.review_status}</span>
                <button type="button" className={`review-action ${item.review_status === 'confirmed' ? 'review-action-active' : ''}`} aria-label={`Xác nhận ${item.id}`} title="Xác nhận vi phạm (bấm lại để bỏ)" disabled={reviewingId !== null} onClick={() => review(item, 'confirmed')}><Check size={13} /></button>
                <button type="button" className={`review-action ${item.review_status === 'rejected' ? 'review-action-active' : ''}`} aria-label={`Bác bỏ ${item.id}`} title="Bác bỏ: AI nhận sai (bấm lại để bỏ)" disabled={reviewingId !== null} onClick={() => review(item, 'rejected')}><X size={13} /></button>
              </td>
              <td><button className="row-more" aria-label={`Chi tiết ${item.id}`} onClick={() => onNotice(`${item.id}: ${item.type} · ${item.camera} · ${item.time} · phát hiện ${item.created_at}. ${REVIEW_LABELS[item.review_status] || ''}.`)}><Ellipsis size={18} /></button></td>
            </tr>
          ))}</tbody>
        </table>
        {items.length === 0 && <div className="empty-state"><ShieldCheck size={22} />{loading ? 'Đang tải...' : 'Chưa có sự kiện phù hợp.'}</div>}
      </div>
      <div className="table-footer">
        <span>
          <strong>{total}</strong> sự kiện{reviewSummary ? ` · ${reviewSummary.pending} chờ rà soát · ${reviewSummary.confirmed} đã xác nhận · ${reviewSummary.rejected} đã bác bỏ` : ''}
        </span>
        <span className="table-pager">
          <button type="button" aria-label="Trang trước" disabled={page <= 1 || loading} onClick={() => setPage((current) => current - 1)}><ChevronLeft size={14} /></button>
          <span>Trang {pages ? page : 0}/{pages}</span>
          <button type="button" aria-label="Trang sau" disabled={page >= pages || loading} onClick={() => setPage((current) => current + 1)}><ChevronRight size={14} /></button>
        </span>
        <button onClick={onExportExcel}><Download size={14} /> Tải Excel</button>
      </div>
    </section>
  );
}
