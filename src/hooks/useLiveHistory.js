import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '../api.js';

const EMPTY_DASHBOARD = {
  summary: { vehicles: 0, vehicles_crossed: 0, violations: 0, analysis_runs: 0, cameras_online: 0, cameras_total: 0 },
};
const CHECK_INTERVAL_MS = 2500;
const RECENT_EVENTS_LIMIT = 20;

// Dashboard + sự kiện mới nhất. Thay vì tải lại toàn bộ mỗi 2 giây, hỏi /api/events/version
// (rất rẻ) và chỉ tải lại khi dữ liệu đổi; tạm dừng khi tab bị ẩn.
export default function useLiveHistory() {
  const [dashboard, setDashboard] = useState(EMPTY_DASHBOARD);
  const [recentEvents, setRecentEvents] = useState([]);
  const [apiState, setApiState] = useState('loading');
  const [refreshKey, setRefreshKey] = useState(0);
  const versionRef = useRef(null);

  const refresh = useCallback(async () => {
    const [dashboardResponse, eventsResponse] = await Promise.all([
      apiFetch('/api/dashboard'),
      apiFetch(`/api/violations?limit=${RECENT_EVENTS_LIMIT}`),
    ]);
    if (!dashboardResponse.ok || !eventsResponse.ok) throw new Error('Không thể tải thống kê.');
    const [dashboardData, eventsData] = await Promise.all([dashboardResponse.json(), eventsResponse.json()]);
    setDashboard(dashboardData);
    setRecentEvents(Array.isArray(eventsData.items) ? eventsData.items : []);
    setApiState('online');
    setRefreshKey((key) => key + 1);
  }, []);

  useEffect(() => {
    let active = true;
    let timer;
    const check = async () => {
      window.clearTimeout(timer);
      if (document.visibilityState === 'visible') {
        try {
          const response = await apiFetch('/api/events/version');
          if (!response.ok) throw new Error('version');
          const { version } = await response.json();
          if (active && version !== versionRef.current) {
            await refresh();
            versionRef.current = version;
          }
        } catch {
          if (active) setApiState('offline');
        }
      }
      if (active) timer = window.setTimeout(check, CHECK_INTERVAL_MS);
    };
    const onVisibilityChange = () => { if (document.visibilityState === 'visible') check(); };
    document.addEventListener('visibilitychange', onVisibilityChange);
    check();
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [refresh]);

  return { dashboard, recentEvents, apiState, refreshKey, refresh };
}
