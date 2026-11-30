import { FileVideo2, FolderOpen, RotateCcw, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { apiFetch } from '../../api.js';

function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return '—';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} MB`;
  return `${Math.max(1, Math.round(bytes / 1024)).toLocaleString('vi-VN')} KB`;
}

function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('vi-VN');
}

// Thư viện video đã tải lên: mở lại để phân tích tiếp, hoặc xóa (kèm kết quả và sự kiện).
export default function VideoLibraryPanel({ refreshKey, busyVideoId, onSelect, onDeleted, onNotice }) {
  const [videos, setVideos] = useState([]);
  const [loading, setLoading] = useState(false);
  const [deletingId, setDeletingId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await apiFetch('/api/videos');
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể tải danh sách video.');
      setVideos(Array.isArray(result.items) ? result.items : []);
    } catch (error) {
      onNotice(error instanceof Error ? error.message : 'Không thể tải danh sách video.');
    } finally {
      setLoading(false);
    }
  }, [onNotice]);

  useEffect(() => { load(); }, [load, refreshKey]);

  async function remove(video) {
    const confirmed = window.confirm(
      `Xóa video "${video.filename}"?\n\nThao tác này xóa vĩnh viễn video gốc, video kết quả, ${video.analysis_runs} lần phân tích và các sự kiện liên quan. Không thể hoàn tác.`,
    );
    if (!confirmed) return;
    setDeletingId(video.id);
    try {
      const response = await apiFetch(`/api/videos/${video.id}`, { method: 'DELETE' });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể xóa video.');
      setVideos((current) => current.filter((item) => item.id !== video.id));
      onNotice(`Đã xóa video ${video.filename} (${result.removed_files.length} tệp).`);
      onDeleted?.(video.id);
    } catch (error) {
      onNotice(error instanceof Error ? error.message : 'Không thể xóa video.');
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <section className="panel video-library-panel" id="video-library">
      <div className="table-heading">
        <div><h2>Thư viện video</h2><p>Video đã tải lên máy chủ; mở lại để phân tích với cấu hình khác</p></div>
        <button type="button" className="camera-live-button" onClick={load} disabled={loading}><RotateCcw size={12} />{loading ? 'Đang tải...' : 'Làm mới'}</button>
      </div>
      <div className="table-scroll">
        <table>
          <thead><tr><th>TÊN TỆP</th><th>DUNG LƯỢNG</th><th>TẢI LÊN</th><th>LẦN PHÂN TÍCH</th><th>PHÂN TÍCH GẦN NHẤT</th><th></th></tr></thead>
          <tbody>{videos.map((video) => (
            <tr key={video.id}>
              <td><span className="vehicle-cell"><span className="vehicle-mark green"><FileVideo2 size={14} /></span>{video.filename}{!video.file_available && <span className="review-status review-rejected">mất tệp</span>}</span></td>
              <td className="time-cell">{formatBytes(video.size_bytes)}</td>
              <td className="time-cell">{formatDate(video.uploaded_at)}</td>
              <td className="time-cell">{video.analysis_runs}</td>
              <td className="time-cell">{formatDate(video.last_analyzed_at)}</td>
              <td className="library-actions">
                <button type="button" className="camera-live-button" disabled={!video.file_available} onClick={() => onSelect(video)}><FolderOpen size={12} />Mở</button>
                <button type="button" className="review-action" aria-label={`Xóa ${video.filename}`} title="Xóa video và mọi kết quả liên quan" disabled={deletingId !== null || busyVideoId === video.id} onClick={() => remove(video)}><Trash2 size={13} /></button>
              </td>
            </tr>
          ))}</tbody>
        </table>
        {videos.length === 0 && <div className="empty-state"><FileVideo2 size={22} />{loading ? 'Đang tải...' : 'Chưa có video nào được tải lên.'}</div>}
      </div>
    </section>
  );
}
