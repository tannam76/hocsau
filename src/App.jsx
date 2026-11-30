import {
    Activity, AlertTriangle, ArrowDownRight, ArrowUpRight, BadgeAlert,
    Camera, ChartNoAxesCombined,
    Check,
    ChevronDown, CircleHelp, Clock3, Download,
    Ellipsis,
    ExternalLink,
    FileVideo2, Filter, LayoutDashboard,
    LoaderCircle,
    Menu,
    Play,
    RotateCcw,
    Search, Settings2,
    FolderOpen, PencilLine, Save, ShieldCheck, SlidersHorizontal, TrafficCone, Trash2, Upload, X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { API_TOKEN, apiFetch, apiMediaUrl, apiWebSocketUrl } from './api.js';
import MetricCard from './components/MetricCard.jsx';
import EventHistoryPanel from './features/events/EventHistoryPanel.jsx';
import EventVideoModal from './features/events/EventVideoModal.jsx';
import VideoLibraryPanel from './features/videos/VideoLibraryPanel.jsx';
import DirectionDebugTable from './features/direction/DirectionDebugTable.jsx';
import DirectionSettingsPanel from './features/direction/DirectionSettingsPanel.jsx';
import RoiOverlay from './features/direction/RoiOverlay.jsx';
import CctvBar from './features/camera/CctvBar.jsx';
import { YOUTUBE_ORIGIN, youtubeCommand, youtubeEmbedUrl } from './features/camera/youtubeEmbed.js';
import { zoneIsValid } from './features/direction/roiGeometry.js';
import {
  DEFAULT_DIRECTION_SETTINGS, closePolygon, normalizeDirectionSettings, zonesForRequest,
} from './features/direction/directionSettings.js';
import useLiveHistory from './hooks/useLiveHistory.js';
import {
  CAMERA_ID_PATTERN, LANE_CLASS_OPTIONS, cameraIdForSource, eventColors, navItems, publicCameraSources,
} from './constants.js';
import {
  getElementLayout, getVideoContentRect, isElementFullyVisible, waitForPaint, waitForScreenCaptureReady,
  waitForWebSocketOpen,
} from './utils/dom.js';
import { MARKER_COLORS, pickMarkerRegion } from './features/screen/autoLocate.js';

function App({ auth = null }) {
  const [activeNav, setActiveNav] = useState('Tổng quan');
  // Dashboard + sự kiện mới nhất; chỉ tải lại khi dữ liệu backend đổi.
  const {
    dashboard, recentEvents: violations, apiState, refreshKey: historyRefreshKey, refresh: refreshHistory,
  } = useLiveHistory();
  const [selectedEvent, setSelectedEvent] = useState(null);
  const [aiAvailable, setAiAvailable] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [lightRoi, setLightRoi] = useState(null);
  const [lightRoiSelecting, setLightRoiSelecting] = useState(false);
  const [lightRoiDraft, setLightRoiDraft] = useState(null);
  const [lightRoiDetecting, setLightRoiDetecting] = useState(false);
  const [redLightBothDirections, setRedLightBothDirections] = useState(false);
  const [cameraId, setCameraId] = useState('camera-01');
  const [directionZones, setDirectionZones] = useState([]);
  const [directionDrawStage, setDirectionDrawStage] = useState('');
  const [directionZoneName, setDirectionZoneName] = useState('Làn 1');
  const [directionDraft, setDirectionDraft] = useState({ polygon: [], directionStart: null, directionEnd: null });
  const [directionSettings, setDirectionSettings] = useState({ ...DEFAULT_DIRECTION_SETTINGS });
  const [directionDebug, setDirectionDebug] = useState(false);
  const [laneZones, setLaneZones] = useState([]);
  const [laneName, setLaneName] = useState('Làn xe máy');
  const [laneClasses, setLaneClasses] = useState(['motorcycle']);
  const [cameraConfigLoading, setCameraConfigLoading] = useState(false);
  const [cameraConfigSaving, setCameraConfigSaving] = useState(false);
  const [videoLayoutVersion, setVideoLayoutVersion] = useState(0);
  const [uploadState, setUploadState] = useState('idle');
  const [allowedDirection, setAllowedDirection] = useState('down');
  const [linePosition, setLinePosition] = useState(0.6);
  const [analysisState, setAnalysisState] = useState('idle');
  const [analysisProgress, setAnalysisProgress] = useState(0);
  const [analysisJobId, setAnalysisJobId] = useState('');
  const [analysisResult, setAnalysisResult] = useState(null);
  const [notice, setNotice] = useState('');
  const [menuOpen, setMenuOpen] = useState(false);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraStarting, setCameraStarting] = useState(false);
  const [ipCameraUrl, setIpCameraUrl] = useState('');
  const [ipCameraConnected, setIpCameraConnected] = useState(false);
  const [embeddedCamera, setEmbeddedCamera] = useState(null);
  const [activeCameraName, setActiveCameraName] = useState('');
  const [ipCameraFrameUrl, setIpCameraFrameUrl] = useState('');
  const [liveDetections, setLiveDetections] = useState([]);
  const [liveStats, setLiveStats] = useState(null);
  const [screenCaptureAvailable, setScreenCaptureAvailable] = useState(false);
  const [screenMonitors, setScreenMonitors] = useState([]);
  const [screenMonitorIndex, setScreenMonitorIndex] = useState('');
  const [screenCaptureTransport, setScreenCaptureTransport] = useState(null);
  const [screenCaptureFallback, setScreenCaptureFallback] = useState(false);
  const [screenMarker, setScreenMarker] = useState(null);
  const [screenAutoLocating, setScreenAutoLocating] = useState(false);
  // Ghim: player YouTube (và khung kết quả) neo cố định ở đáy cửa sổ, to, không trôi khi cuộn.
  // Mặc định ghim khi mở camera; người dùng bật/tắt bằng nút Ghim / Bỏ ghim.
  const [playerPinned, setPlayerPinned] = useState(true);
  // Mặc định khóa tương tác: lớp chắn trong suốt phủ lên player nên rê/nhấn chuột không làm
  // YouTube hiện thanh điều khiển hay tạm dừng. Mở khóa tạm thời khi cần chọn chất lượng...
  const [playerUnlocked, setPlayerUnlocked] = useState(false);
  const screenCapturePinned = Boolean(embeddedCamera) && playerPinned;
  const [youtubeFrameBounds, setYoutubeFrameBounds] = useState(null);
  const [screenRegion, setScreenRegion] = useState(null);
  const [screenRegionNeedsReselect, setScreenRegionNeedsReselect] = useState(false);
  const [screenCaptureActive, setScreenCaptureActive] = useState(false);
  const [screenCaptureStarting, setScreenCaptureStarting] = useState(false);
  const [screenCaptureSessionId, setScreenCaptureSessionId] = useState('');
  const [screenCaptureFrameUrl, setScreenCaptureFrameUrl] = useState('');
  const [screenSelectionOpen, setScreenSelectionOpen] = useState(false);
  const [screenSelectionLoading, setScreenSelectionLoading] = useState(false);
  const [screenSelectionImageUrl, setScreenSelectionImageUrl] = useState('');
  const [screenSelectionDimensions, setScreenSelectionDimensions] = useState(null);
  const [screenSelectionRect, setScreenSelectionRect] = useState(null);
  const [screenSelectionError, setScreenSelectionError] = useState('');
  const [screenCaptureStats, setScreenCaptureStats] = useState(null);
  const [screenCaptureEvents, setScreenCaptureEvents] = useState([]);
  const [screenCaptureSetupError, setScreenCaptureSetupError] = useState('');
  const inputRef = useRef(null);
  const analysisPreviewVideoRef = useRef(null);
  const lightRoiDragRef = useRef(null);
  const cameraVideoRef = useRef(null);
  const youtubePlayerRef = useRef(null);
  const cameraCanvasRef = useRef(null);
  const cameraStreamRef = useRef(null);
  const cameraTimerRef = useRef(null);
  const cameraBusyRef = useRef(false);
  const ipCameraFrameRef = useRef('');
  const screenCaptureFrameRef = useRef('');
  const screenCaptureSocketRef = useRef(null);
  const screenCaptureStreamRef = useRef(null);
  const screenCapturePumpRef = useRef(null);
  const screenCaptureBusyRef = useRef(false);
  const screenCaptureVideoRef = useRef(null);
  const screenSelectionImageRef = useRef(null);
  const screenSelectionUrlRef = useRef('');
  const screenSelectionDragRef = useRef(null);
  const screenSelectionAnchorRef = useRef(null);
  const screenRegionAnchorRef = useRef(null);
  const liveFrameRef = useRef(null);
  const screenRegionRevisionRef = useRef(0);

  useEffect(() => {
    let active = true;
    apiFetch('/api/health')
      .then((response) => response.ok ? response.json() : Promise.reject())
      .then((data) => {
        if (active) {
          setAiAvailable(data.ai_enabled === true);
          setScreenCaptureAvailable(data.features?.screen_capture === true);
        }
      })
      .catch(() => { if (active) setAiAvailable(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (apiState === 'online' && !selectedFile) loadCameraConfig({ silent: true });
  }, [apiState]);

  useEffect(() => {
    let active = true;
    apiFetch('/api/screen/monitors')
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Không thể lấy danh sách màn hình.');
        return data.monitors || [];
      })
      .then((monitors) => {
        if (!active) return;
        setScreenMonitors(monitors);
        if (monitors.length) {
          setScreenMonitorIndex(String(monitors[0].index));
        }
      })
      .catch((error) => {
        if (active) setScreenCaptureSetupError(error instanceof Error ? error.message : 'MSS không khả dụng.');
      });
    return () => { active = false; };
  }, []);

  // Giữ livestream luôn phát: định kỳ gửi lệnh playVideo (vô hại khi đang phát) qua IFrame API.
  useEffect(() => {
    if (!embeddedCamera || playerUnlocked) return undefined;
    const keepPlaying = () => {
      const target = youtubePlayerRef.current?.contentWindow;
      if (!target) return;
      try {
        target.postMessage(youtubeCommand('mute'), YOUTUBE_ORIGIN);
        target.postMessage(youtubeCommand('playVideo'), YOUTUBE_ORIGIN);
      } catch {
        // iframe chưa sẵn sàng: lần lặp sau thử lại.
      }
    };
    const timer = window.setInterval(keepPlaying, 4000);
    const iframe = youtubePlayerRef.current;
    iframe?.addEventListener('load', keepPlaying);
    return () => {
      window.clearInterval(timer);
      iframe?.removeEventListener('load', keepPlaying);
    };
  }, [embeddedCamera, playerUnlocked]);

  // Mở khóa tương tác chỉ là tạm thời: tự khóa lại sau 20 giây.
  useEffect(() => {
    if (!playerUnlocked) return undefined;
    const timer = window.setTimeout(() => setPlayerUnlocked(false), 20000);
    return () => window.clearTimeout(timer);
  }, [playerUnlocked]);

  useEffect(() => {
    if (!embeddedCamera) {
      setYoutubeFrameBounds(null);
      return undefined;
    }

    const iframe = youtubePlayerRef.current;
    if (!iframe) return undefined;
    let animationFrame = 0;
    const updateBounds = () => {
      window.cancelAnimationFrame(animationFrame);
      animationFrame = window.requestAnimationFrame(() => {
        const layout = getElementLayout(iframe);
        if (!layout) return;
        const dpr = layout.devicePixelRatio;
        setYoutubeFrameBounds({
          x: Math.round(layout.left),
          y: Math.round(layout.top),
          width: Math.round(layout.width),
          height: Math.round(layout.height),
          pixelWidth: Math.round(layout.width * dpr),
          pixelHeight: Math.round(layout.height * dpr),
          devicePixelRatio: dpr,
          visible: isElementFullyVisible(iframe),
        });
      });
    };

    const resizeObserver = typeof ResizeObserver === 'undefined'
      ? null
      : new ResizeObserver(updateBounds);
    resizeObserver?.observe(iframe);
    window.addEventListener('scroll', updateBounds, true);
    window.addEventListener('resize', updateBounds);
    window.visualViewport?.addEventListener('scroll', updateBounds);
    window.visualViewport?.addEventListener('resize', updateBounds);
    updateBounds();
    return () => {
      window.cancelAnimationFrame(animationFrame);
      resizeObserver?.disconnect();
      window.removeEventListener('scroll', updateBounds, true);
      window.removeEventListener('resize', updateBounds);
      window.visualViewport?.removeEventListener('scroll', updateBounds);
      window.visualViewport?.removeEventListener('resize', updateBounds);
    };
  }, [embeddedCamera]);

  useEffect(() => {
    if (!notice) return undefined;
    const timer = window.setTimeout(() => setNotice(''), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => () => { if (selectedFile?.url) URL.revokeObjectURL(selectedFile.url); }, [selectedFile]);

  useEffect(() => {
    const video = analysisPreviewVideoRef.current;
    if (!video) return undefined;
    const updateLayout = () => setVideoLayoutVersion((version) => version + 1);
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(updateLayout);
    observer?.observe(video);
    window.addEventListener('resize', updateLayout);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', updateLayout);
    };
  }, [selectedFile, analysisResult]);

  useEffect(() => () => {
    if (cameraTimerRef.current) window.clearInterval(cameraTimerRef.current);
    cameraStreamRef.current?.getTracks().forEach((track) => track.stop());
    if (screenCapturePumpRef.current) window.clearInterval(screenCapturePumpRef.current);
    screenCaptureStreamRef.current?.getTracks().forEach((track) => track.stop());
    if (screenCaptureSocketRef.current) screenCaptureSocketRef.current.close();
  }, []);

  useEffect(() => {
    if (!ipCameraConnected) return undefined;
    let active = true;
    let timer;
    const pollFrame = async () => {
      try {
        const response = await apiFetch('/api/camera/frame');
        if (!response.ok) {
          const error = await response.json();
          throw new Error(error.detail || 'Không thể nhận khung hình từ camera IP.');
        }
        const frameUrl = URL.createObjectURL(await response.blob());
        if (!active) {
          URL.revokeObjectURL(frameUrl);
          return;
        }
        if (ipCameraFrameRef.current) URL.revokeObjectURL(ipCameraFrameRef.current);
        ipCameraFrameRef.current = frameUrl;
        setIpCameraFrameUrl(frameUrl);
        setLiveStats({
          count: Number(response.headers.get('X-Vehicle-Count') || 0),
          generatedAt: response.headers.get('X-Generated-At'),
        });
      } catch (error) {
        if (active) {
          setNotice(error instanceof Error ? error.message : 'Mất kết nối camera IP.');
          setIpCameraConnected(false);
          apiFetch('/api/camera/disconnect', { method: 'POST' }).catch(() => {});
        }
      }
      if (active) timer = window.setTimeout(pollFrame, 800);
    };
    pollFrame();
    return () => {
      active = false;
      window.clearTimeout(timer);
      if (ipCameraFrameRef.current) URL.revokeObjectURL(ipCameraFrameRef.current);
      ipCameraFrameRef.current = '';
      setIpCameraFrameUrl('');
    };
  }, [ipCameraConnected]);

  useEffect(() => {
    if (!screenCaptureActive || screenCaptureTransport !== 'mss') return undefined;
    let active = true;
    let timer;
    const pollScreenCapture = async () => {
      try {
        const statusResponse = await apiFetch('/api/screen/status');
        const status = await statusResponse.json();
        if (!statusResponse.ok) throw new Error(status.detail || 'Không thể lấy trạng thái Screen Capture.');
        if (!active) return;
        setScreenCaptureStats({
          count: status.vehicle_count || 0,
          tracks: status.track_count || 0,
          crossed: status.vehicles_crossed || 0,
          violations: status.violation_count || 0,
          fps: status.fps || 0,
          device: status.inference_device || '—',
          status: status.status,
          visible: status.capture_visible !== false,
        });
        setScreenCaptureEvents(status.events || []);
        if (status.status === 'failed') {
          setScreenCaptureActive(false);
          setScreenCaptureSessionId('');
          setNotice(status.error || 'Screen Capture thất bại.');
          return;
        }
        if (status.status === 'stopped') {
          setScreenCaptureActive(false);
          setScreenCaptureSessionId('');
          return;
        }
        if (status.status === 'running' && status.capture_visible !== false) {
          const frameResponse = await apiFetch('/api/screen/frame');
          if (!frameResponse.ok) {
            const error = await frameResponse.json();
            throw new Error(error.detail || 'Không thể tải khung hình Screen Capture.');
          }
          const frameUrl = URL.createObjectURL(await frameResponse.blob());
          if (!active) {
            URL.revokeObjectURL(frameUrl);
            return;
          }
          if (screenCaptureFrameRef.current) URL.revokeObjectURL(screenCaptureFrameRef.current);
          screenCaptureFrameRef.current = frameUrl;
          setScreenCaptureFrameUrl(frameUrl);
        }
      } catch (error) {
        if (active) {
          setScreenCaptureActive(false);
          setNotice(error instanceof Error ? error.message : 'Không thể đọc Screen Capture.');
        }
      }
      if (active) timer = window.setTimeout(pollScreenCapture, 100);
    };
    pollScreenCapture();
    return () => {
      active = false;
      window.clearTimeout(timer);
      if (screenCaptureFrameRef.current) URL.revokeObjectURL(screenCaptureFrameRef.current);
      screenCaptureFrameRef.current = '';
      setScreenCaptureFrameUrl('');
    };
  }, [screenCaptureActive, screenCaptureTransport]);

  useEffect(() => {
    if (
      !screenCaptureActive
      || screenCaptureTransport !== 'mss'
      || !embeddedCamera
      || !screenCaptureSessionId
    ) return undefined;

    const anchor = screenRegionAnchorRef.current;
    const iframe = youtubePlayerRef.current;
    const monitor = screenMonitors.find((item) => item.index === anchor?.monitorIndex);
    if (!anchor || !iframe || !monitor) return undefined;

    let active = true;
    let timer = 0;
    let lastSignature = '';
    let lastValidRegion = { ...anchor.region };
    let errorShown = false;
    const synchronizeRegion = async () => {
      if (!active) return;
      const layout = getElementLayout(iframe);
      let visible = Boolean(layout && isElementFullyVisible(iframe));
      let region = lastValidRegion;

      if (layout && visible) {
        const dpr = layout.devicePixelRatio;
        const baseDpr = anchor.layout.devicePixelRatio;
        const movementX = layout.left - anchor.layout.left;
        const movementY = layout.top - anchor.layout.top;
        const candidate = {
          x: Math.round(anchor.region.x + movementX * dpr),
          y: Math.round(anchor.region.y + movementY * dpr),
          width: Math.round(anchor.region.width * layout.width / anchor.layout.width * dpr / baseDpr),
          height: Math.round(anchor.region.height * layout.height / anchor.layout.height * dpr / baseDpr),
        };
        if (
          candidate.x >= 0
          && candidate.y >= 0
          && candidate.width >= 64
          && candidate.height >= 64
          && candidate.x + candidate.width <= monitor.width
          && candidate.y + candidate.height <= monitor.height
        ) {
          region = candidate;
          lastValidRegion = candidate;
        } else {
          visible = false;
        }
      }

      const payload = {
        session_id: screenCaptureSessionId,
        revision: ++screenRegionRevisionRef.current,
        monitor_index: monitor.index,
        ...region,
        visible,
      };
      const signature = JSON.stringify({ ...payload, revision: undefined });
      if (signature === lastSignature) return;
      lastSignature = signature;
      try {
        const response = await apiFetch('/api/screen/region', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Không thể đồng bộ vùng MSS với player YouTube.');
      } catch (error) {
        if (active && !errorShown) {
          errorShown = true;
          setNotice(error instanceof Error ? error.message : 'Không thể cập nhật vùng Screen Capture.');
        }
      }
    };
    const scheduleSynchronization = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(synchronizeRegion, 40);
    };
    const resizeObserver = typeof ResizeObserver === 'undefined'
      ? null
      : new ResizeObserver(scheduleSynchronization);
    resizeObserver?.observe(iframe);
    window.addEventListener('resize', scheduleSynchronization);
    window.addEventListener('scroll', scheduleSynchronization, true);
    window.visualViewport?.addEventListener('resize', scheduleSynchronization);
    window.visualViewport?.addEventListener('scroll', scheduleSynchronization);
    synchronizeRegion();
    return () => {
      active = false;
      window.clearTimeout(timer);
      resizeObserver?.disconnect();
      window.removeEventListener('resize', scheduleSynchronization);
      window.removeEventListener('scroll', scheduleSynchronization, true);
      window.visualViewport?.removeEventListener('resize', scheduleSynchronization);
      window.visualViewport?.removeEventListener('scroll', scheduleSynchronization);
    };
  }, [screenCaptureActive, screenCaptureTransport, screenCaptureSessionId, embeddedCamera, screenMonitors, screenCapturePinned]);

  useEffect(() => {
    if (!screenSelectionOpen) return undefined;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') closeScreenSelection();
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', closeOnEscape);
    };
  }, [screenSelectionOpen]);

  useEffect(() => {
    if (!screenCaptureActive || !screenCaptureSessionId) return undefined;
    const stopOnPageExit = () => {
      apiFetch('/api/screen/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: screenCaptureSessionId }),
        keepalive: true,
      }).catch(() => {});
    };
    window.addEventListener('pagehide', stopOnPageExit);
    return () => window.removeEventListener('pagehide', stopOnPageExit);
  }, [screenCaptureActive, screenCaptureSessionId]);

  useEffect(() => {
    if (!analysisJobId) return undefined;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        const response = await apiFetch(`/api/analysis/${analysisJobId}`);
        const job = await response.json();
        if (!response.ok) throw new Error(job.detail || 'Không thể lấy trạng thái phân tích.');
        if (!active) return;
        setAnalysisProgress(job.progress || 0);
        if (job.status === 'completed') {
          setAnalysisResult(job);
          setAnalysisState('completed');
          setAnalysisJobId('');
          setNotice('YOLO26 đã phân tích xong. Hãy rà soát các sự kiện AI.');
          refreshHistory().catch((error) => {
            if (active) setNotice(error instanceof Error ? error.message : 'Không thể cập nhật lịch sử phân tích.');
          });
          return;
        }
        if (job.status === 'failed') {
          setAnalysisState('failed');
          setAnalysisJobId('');
          setNotice(job.error || 'Phân tích video thất bại.');
          return;
        }
        if (job.status === 'cancelled') {
          setAnalysisState('idle');
          setAnalysisJobId('');
          setAnalysisProgress(0);
          setNotice('Đã hủy phân tích video.');
          return;
        }
        setAnalysisState(job.status);
      } catch (error) {
        if (active) {
          setAnalysisState('failed');
          setAnalysisJobId('');
          setNotice(error instanceof Error ? error.message : 'Không thể kiểm tra trạng thái phân tích.');
        }
        return;
      }
      if (active) timer = window.setTimeout(poll, 1200);
    };
    poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [analysisJobId]);

  const categories = useMemo(() => {
    // Đếm trên toàn bộ dữ liệu (dashboard), không chỉ các sự kiện mới nhất.
    const counts = dashboard.summary?.events_by_type || {};
    const maximum = Math.max(1, ...Object.values(counts));
    return Object.entries(counts).map(([label, count]) => ({
      label,
      count,
      color: eventColors[label] || '#72a88b',
      width: `${Math.max(4, Math.round(count * 100 / maximum))}%`,
    }));
  }, [dashboard]);

  const summary = dashboard.summary || {};
  const reviewRate = summary.vehicles_crossed
    ? `${(summary.violations * 100 / summary.vehicles_crossed).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%`
    : '—';
  const selectedPublicCamera = publicCameraSources.find((camera) => camera.url === ipCameraUrl.trim());
  const selectedScreenMonitor = screenMonitors.find((monitor) => String(monitor.index) === screenMonitorIndex);
  const screenCapturePending = screenCaptureActive || screenCaptureStarting;
  const liveCameraActive = cameraActive || ipCameraConnected || screenCaptureActive;

  function stopCamera() {
    if (cameraTimerRef.current) {
      window.clearInterval(cameraTimerRef.current);
      cameraTimerRef.current = null;
    }
    const hadWebcamStream = Boolean(cameraStreamRef.current);
    cameraStreamRef.current?.getTracks().forEach((track) => track.stop());
    cameraStreamRef.current = null;
    if (hadWebcamStream) {
      // Đóng file ghi webcam để backend chuyển sang H.264 và mở được video sự kiện.
      apiFetch('/api/camera/webcam/stop', { method: 'POST' }).catch(() => {});
    }
    cameraBusyRef.current = false;
    setCameraActive(false);
    setCameraStarting(false);
    setLiveDetections([]);
    setLiveStats(null);
  }

  function changeScreenMonitor(event) {
    const index = event.target.value;
    setScreenMonitorIndex(index);
    setScreenRegion(null);
    setScreenRegionNeedsReselect(true);
    screenRegionAnchorRef.current = null;
    screenSelectionAnchorRef.current = null;
  }

  function closeScreenSelection() {
    setScreenSelectionOpen(false);
    setScreenSelectionLoading(false);
    setScreenSelectionError('');
    setScreenSelectionRect(null);
    screenSelectionDragRef.current = null;
    screenSelectionAnchorRef.current = null;
    if (screenSelectionUrlRef.current) {
      URL.revokeObjectURL(screenSelectionUrlRef.current);
      screenSelectionUrlRef.current = '';
    }
    setScreenSelectionImageUrl('');
    setScreenSelectionDimensions(null);
  }

  async function chooseScreenRegion() {
    if (!selectedScreenMonitor || screenSelectionLoading || screenCaptureStarting) return;
    if (screenCaptureActive && !(await stopScreenCapture())) return;
    if (embeddedCamera) setPlayerPinned(true);
    setScreenSelectionError('');
    setScreenSelectionLoading(true);
    try {
      const response = await apiFetch(
        `/api/screen/snapshot?monitor_index=${screenMonitorIndex}`,
        { cache: 'no-store' },
      );
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Không thể chụp ảnh màn hình để chọn vùng.');
      }
      const dimensions = {
        width: Number(response.headers.get('X-Capture-Width')),
        height: Number(response.headers.get('X-Capture-Height')),
        left: Number(response.headers.get('X-Monitor-Left')),
        top: Number(response.headers.get('X-Monitor-Top')),
      };
      if (
        !Number.isInteger(dimensions.width)
        || !Number.isInteger(dimensions.height)
        || dimensions.width < 64
        || dimensions.height < 64
      ) {
        throw new Error('Backend trả về kích thước ảnh màn hình không hợp lệ.');
      }
      const url = URL.createObjectURL(await response.blob());
      screenSelectionAnchorRef.current = embeddedCamera
        ? getElementLayout(youtubePlayerRef.current)
        : null;
      if (screenSelectionUrlRef.current) URL.revokeObjectURL(screenSelectionUrlRef.current);
      screenSelectionUrlRef.current = url;
      setScreenSelectionImageUrl(url);
      setScreenSelectionDimensions(dimensions);
      setScreenSelectionRect(null);
      setScreenSelectionOpen(true);
      setScreenMonitors((current) => current.map((monitor) => (
        monitor.index === Number(screenMonitorIndex)
          ? { ...monitor, ...dimensions }
          : monitor
      )));
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Không thể chụp màn hình.';
      setScreenSelectionError(message);
      setNotice(message);
    } finally {
      setScreenSelectionLoading(false);
    }
  }

  function getScreenSelectionPoint(event) {
    const image = screenSelectionImageRef.current;
    if (!image || !image.naturalWidth || !image.naturalHeight) return null;
    const bounds = image.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(image.naturalWidth, (event.clientX - bounds.left) * image.naturalWidth / bounds.width)),
      y: Math.max(0, Math.min(image.naturalHeight, (event.clientY - bounds.top) * image.naturalHeight / bounds.height)),
    };
  }

  function beginScreenRegionSelection(event) {
    if (event.button !== 0) return;
    const point = getScreenSelectionPoint(event);
    if (!point) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const drag = { startX: point.x, startY: point.y, currentX: point.x, currentY: point.y };
    screenSelectionDragRef.current = drag;
    setScreenSelectionRect(drag);
    setScreenSelectionError('');
  }

  function moveScreenRegionSelection(event) {
    const drag = screenSelectionDragRef.current;
    const point = getScreenSelectionPoint(event);
    if (!drag || !point) return;
    const next = { ...drag, currentX: point.x, currentY: point.y };
    screenSelectionDragRef.current = next;
    setScreenSelectionRect(next);
  }

  function finishScreenRegionSelection(event) {
    const drag = screenSelectionDragRef.current;
    const point = getScreenSelectionPoint(event);
    if (!drag) return;
    if (!point) {
      screenSelectionDragRef.current = null;
      return;
    }
    const left = Math.round(Math.min(drag.startX, point.x));
    const top = Math.round(Math.min(drag.startY, point.y));
    const width = Math.round(Math.abs(point.x - drag.startX));
    const height = Math.round(Math.abs(point.y - drag.startY));
    screenSelectionDragRef.current = null;
    setScreenSelectionRect({
      startX: left,
      startY: top,
      currentX: left + width,
      currentY: top + height,
    });
    if (width < 64 || height < 64) {
      setScreenSelectionError('Khoanh vùng video rộng và cao tối thiểu 64 pixel.');
      return;
    }
    const lockedRegion = { x: left, y: top, width, height };
    setScreenRegion(lockedRegion);
    setScreenRegionNeedsReselect(false);
    const layout = screenSelectionAnchorRef.current;
    screenRegionAnchorRef.current = layout
      ? {
          layout,
          region: lockedRegion,
          monitorIndex: Number(screenMonitorIndex),
        }
      : null;
    closeScreenSelection();
    setNotice('Đã khóa vùng MSS tại vị trí vừa chọn. Bấm “Chọn lại vùng” nếu muốn thay đổi.');
  }

  function cancelScreenRegionSelection() {
    screenSelectionDragRef.current = null;
    setScreenSelectionRect(null);
  }

  async function startScreenCapture(event) {
    event.preventDefault();
    if (!selectedScreenMonitor || screenCaptureStarting || screenCaptureActive) return;
    if (!screenRegion || screenRegionNeedsReselect) {
      setNotice('Hãy bấm “Chọn vùng camera” và khoanh vùng video trên ảnh màn hình.');
      return;
    }
    await beginMssCapture(Number(screenMonitorIndex), screenRegion, selectedScreenMonitor);
  }

  // Bắt đầu phiên MSS với vùng đã biết (chọn tay hoặc tự tìm). Trả về true nếu đã chạy.
  async function beginMssCapture(monitorIndex, region, monitor) {
    if (
      region.x < 0
      || region.y < 0
      || region.width < 64
      || region.height < 64
      || region.x + region.width > monitor.width
      || region.y + region.height > monitor.height
    ) {
      setNotice('Vùng đã chọn không còn khớp kích thước màn hình. Hãy chọn lại vùng camera.');
      setScreenRegionNeedsReselect(true);
      return false;
    }
    setScreenCaptureStarting(true);
    if (cameraActive) stopCamera();
    if (ipCameraConnected) await disconnectIpCamera();
    leaveVideoMode();
    try {
      const requestStart = () => apiFetch('/api/screen/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          monitor_index: monitorIndex,
          ...region,
          camera_id: cameraId,
          allowed_direction: allowedDirection,
          line_position: linePosition,
          direction_zones: zonesForRequest(directionZones),
          light_roi: lightRoi ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2] : null,
        }),
      });
      let response = await requestStart();
      if (response.status === 409) {
        // Backend còn một phiên cũ mà giao diện không còn giữ (ví dụ vừa tải lại trang):
        // dừng phiên đó rồi bắt đầu lại, thay vì báo lỗi và để người dùng kẹt.
        await stopOrphanScreenCapture();
        response = await requestStart();
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể bắt đầu Screen Capture.');
      if (!result.session_id) throw new Error('Backend không trả về session_id cho Screen Capture.');
      setScreenCaptureSessionId(result.session_id);
      setScreenCaptureStats({ count: 0, tracks: 0, crossed: 0, violations: 0, fps: 0, status: 'starting' });
      setScreenCaptureEvents([]);
      setScreenCaptureTransport('mss');
      setScreenCaptureActive(true);
      setActiveCameraName('Screen Capture');
      setNotice('Screen Capture đang chạy trên backend cục bộ.');
      return true;
    } catch (error) {
      setScreenCaptureSessionId('');
      setNotice(error instanceof Error ? error.message : 'Không thể bắt đầu Screen Capture.');
      return false;
    } finally {
      setScreenCaptureStarting(false);
    }
  }

  // Dừng phiên Screen Capture đang chạy trên backend dù giao diện không biết session_id.
  async function stopOrphanScreenCapture() {
    try {
      await apiFetch('/api/screen/stop', { method: 'POST' });
      for (let attempt = 0; attempt < 12; attempt += 1) {
        const status = await (await apiFetch('/api/screen/status')).json();
        if (!['starting', 'running', 'stopping'].includes(status.status)) return;
        await new Promise((resolve) => { window.setTimeout(resolve, 500); });
      }
    } catch {
      // Lần bắt đầu lại ngay sau đây sẽ báo lỗi cụ thể nếu vẫn chưa dừng được.
    }
  }

  // Phủ lớp màu đánh dấu đúng vị trí iframe rồi nhờ backend tìm nó trên ảnh màn hình.
  async function scanScreenMarker(iframe, color) {
    const bounds = iframe.getBoundingClientRect();
    setScreenMarker({
      left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height,
      color: `rgb(${color.join(',')})`,
    });
    await waitForPaint(220);
    const response = await apiFetch('/api/screen/locate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ color }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Backend không thể chụp màn hình để tìm khung player.');
    return result.matches || [];
  }

  // MSS: tự xác định màn hình + vùng pixel vật lý của player YouTube rồi bắt đầu xử lý.
  async function autoLocateYoutubeRegion() {
    if (!embeddedCamera || screenAutoLocating || screenCaptureStarting) return;
    if (!screenCaptureAvailable) {
      setNotice('MSS chưa sẵn sàng trên backend nên không thể tự tìm khung YouTube.');
      return;
    }
    if (!aiAvailable) {
      setNotice('YOLO26 chưa sẵn sàng. Kiểm tra Ultralytics và trạng thái backend trước khi bắt đầu.');
      return;
    }
    if (screenCaptureActive && !(await stopScreenCapture())) return;
    setScreenCaptureFallback(true);
    setPlayerPinned(true); // player phải hiện đầy đủ trên màn hình thì mới dò được
    setScreenAutoLocating(true);
    try {
      await waitForPaint(250); // chờ player chuyển sang vị trí ghim
      const iframe = youtubePlayerRef.current;
      if (!iframe?.isConnected || !isElementFullyVisible(iframe)) {
        throw new Error('Player YouTube đang bị che hoặc nằm ngoài cửa sổ. Hãy để player hiện đầy đủ rồi thử lại.');
      }
      const first = await scanScreenMarker(iframe, MARKER_COLORS[0]);
      const second = await scanScreenMarker(iframe, MARKER_COLORS[1]);
      setScreenMarker(null);
      const layout = getElementLayout(iframe);
      const located = pickMarkerRegion(first, second, layout);
      if (!located) {
        throw new Error('Không tự tìm được khung YouTube trên màn hình (cửa sổ trình duyệt có thể đang bị che). Hãy khoanh vùng thủ công.');
      }
      const { monitorIndex, monitor, region } = located;
      setScreenMonitors((current) => (
        current.some((item) => item.index === monitorIndex)
          ? current.map((item) => (item.index === monitorIndex ? { ...item, ...monitor } : item))
          : [...current, { index: monitorIndex, ...monitor }]
      ));
      setScreenMonitorIndex(String(monitorIndex));
      setScreenRegion(region);
      setScreenRegionNeedsReselect(false);
      // Neo vùng vào iframe: khi player cuộn/đổi kích thước, vùng MSS tự đi theo.
      screenRegionAnchorRef.current = { layout, region, monitorIndex };
      await waitForPaint(120); // lớp đánh dấu đã biến mất trước khi backend chụp khung đầu tiên
      if (await beginMssCapture(monitorIndex, region, monitor)) {
        setNotice(`Đã tự tìm khung YouTube trên màn hình ${monitorIndex}: ${region.width}×${region.height} tại (${region.x}, ${region.y}). YOLO26 đang xử lý.`);
      }
    } catch (error) {
      setScreenMarker(null);
      setNotice(error instanceof Error ? error.message : 'Không thể tự tìm khung YouTube.');
      if (selectedScreenMonitor) await chooseScreenRegion();
    } finally {
      setScreenAutoLocating(false);
    }
  }

  function releaseBrowserCapture(socket, stream) {
    if (screenCapturePumpRef.current) {
      window.clearInterval(screenCapturePumpRef.current);
      screenCapturePumpRef.current = null;
    }
    if (screenCaptureSocketRef.current === socket) screenCaptureSocketRef.current = null;
    if (screenCaptureStreamRef.current === stream) screenCaptureStreamRef.current = null;
    screenCaptureBusyRef.current = false;
    if (screenCaptureVideoRef.current?.srcObject === stream) {
      screenCaptureVideoRef.current.srcObject = null;
    }
    stream?.getTracks().forEach((track) => track.stop());
    if (socket && socket.readyState < WebSocket.CLOSING) socket.close();
    if (screenCaptureFrameRef.current) {
      URL.revokeObjectURL(screenCaptureFrameRef.current);
      screenCaptureFrameRef.current = '';
    }
    setScreenCaptureFrameUrl('');
  }

  async function startYoutubeScreenCapture() {
    if (screenCaptureActive) {
      await stopScreenCapture();
      return;
    }
    if (!embeddedCamera || screenCaptureStarting) return;
    if (!aiAvailable) {
      setNotice(apiState === 'offline'
        ? 'Không kết nối được backend tại localhost:8000. Hãy khởi động FastAPI rồi thử lại.'
        : 'YOLO26 chưa sẵn sàng. Kiểm tra Ultralytics và trạng thái backend trước khi bắt đầu.');
      return;
    }

    const cropTargetApi = window.CropTarget;
    const trackPrototype = window.MediaStreamTrack?.prototype;
    if (
      !navigator.mediaDevices?.getDisplayMedia
      || typeof cropTargetApi?.fromElement !== 'function'
      || typeof trackPrototype?.cropTo !== 'function'
    ) {
      setScreenCaptureFallback(true);
      const message = screenCaptureAvailable
        ? 'Trình duyệt chưa hỗ trợ Region Capture; chuyển sang MSS và tự tìm khung player.'
        : 'Trình duyệt chưa hỗ trợ Region Capture và backend chưa sẵn sàng cho MSS.';
      setScreenCaptureSetupError(message);
      setNotice(message);
      if (screenCaptureAvailable) await autoLocateYoutubeRegion();
      return;
    }

    const iframe = youtubePlayerRef.current;
    if (!iframe?.isConnected) {
      setNotice('Player YouTube chưa sẵn sàng. Hãy đợi player tải xong rồi thử lại.');
      return;
    }

    setScreenCaptureStarting(true);
    let stream = null;
    let socket = null;
    try {
      if (cameraActive) stopCamera();
      if (ipCameraConnected) await disconnectIpCamera();
      leaveVideoMode();

      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 15, max: 30 } },
        audio: false,
        preferCurrentTab: true,
        selfBrowserSurface: 'include',
        surfaceSwitching: 'include',
        systemAudio: 'exclude',
      });
      const track = stream.getVideoTracks()[0];
      if (!track) throw new Error('Không nhận được video track từ quyền chia sẻ màn hình.');

      const cropTarget = await cropTargetApi.fromElement(iframe);
      await track.cropTo(cropTarget);
      const video = screenCaptureVideoRef.current;
      if (!video) throw new Error('Không thể khởi tạo bộ giải mã video Screen Capture.');
      video.srcObject = stream;
      await video.play();
      if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
        await new Promise((resolve, reject) => {
          const timeout = window.setTimeout(() => {
            video.removeEventListener('loadeddata', onLoaded);
            reject(new Error('Không nhận được frame từ player đã crop.'));
          }, 8000);
          const onLoaded = () => {
            window.clearTimeout(timeout);
            resolve();
          };
          video.addEventListener('loadeddata', onLoaded, { once: true });
        });
      }

      // Token gửi trong thông điệp start thay vì URL (tránh lộ qua log).
      socket = new WebSocket(apiWebSocketUrl('/api/screen/ws', ''));
      socket.binaryType = 'blob';
      screenCaptureSocketRef.current = socket;
      screenCaptureStreamRef.current = stream;
      await waitForWebSocketOpen(socket);
      socket.send(JSON.stringify({
        type: 'start',
        ...(API_TOKEN ? { access_token: API_TOKEN } : {}),
        camera_id: cameraId,
        allowed_direction: allowedDirection,
        line_position: linePosition,
        direction_zones: zonesForRequest(directionZones),
        light_roi: lightRoi ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2] : null,
      }));
      const readyMessage = await waitForScreenCaptureReady(socket);

      if (!readyMessage.session_id) {
        releaseBrowserCapture(socket, stream);
        throw new Error('Backend không trả về session_id cho phiên Region Capture.');
      }
      setScreenCaptureSessionId(readyMessage.session_id);
      setScreenCaptureStats({ count: 0, tracks: 0, crossed: 0, violations: 0, fps: 0, status: 'running' });
      setScreenCaptureEvents([]);
      setScreenCaptureTransport('region');
      setScreenCaptureActive(true);
      setActiveCameraName('YouTube · Region Capture');

      socket.addEventListener('message', (event) => {
        if (typeof event.data === 'string') {
          let message;
          try {
            message = JSON.parse(event.data);
          } catch {
            screenCaptureBusyRef.current = false;
            setNotice('Backend trả về dữ liệu Screen Capture không hợp lệ.');
            return;
          }
          if (message.type === 'result') {
            const metrics = message.metrics || {};
            setScreenCaptureStats({
              count: metrics.vehicle_count || 0,
              tracks: metrics.track_count || 0,
              crossed: metrics.vehicles_crossed || 0,
              violations: metrics.violation_count || 0,
              fps: metrics.fps || 0,
              device: metrics.inference_device || '—',
              status: metrics.status || 'running',
              trackingReset: message.tracking_reset === true,
            });
            setScreenCaptureEvents(metrics.events || []);
          } else if (message.type === 'frame_error') {
            screenCaptureBusyRef.current = false;
            setNotice(message.error || 'Backend từ chối frame không hợp lệ.');
          } else if (message.type === 'error') {
            screenCaptureBusyRef.current = false;
            setNotice(message.error || 'Screen Capture WebSocket gặp lỗi.');
          }
          return;
        }

        const frameUrl = URL.createObjectURL(event.data);
        if (screenCaptureFrameRef.current) URL.revokeObjectURL(screenCaptureFrameRef.current);
        screenCaptureFrameRef.current = frameUrl;
        setScreenCaptureFrameUrl(frameUrl);
        screenCaptureBusyRef.current = false;
      });
      socket.addEventListener('close', () => {
        if (screenCaptureSocketRef.current !== socket) return;
        releaseBrowserCapture(socket, stream);
        setScreenCaptureActive(false);
        setScreenCaptureTransport(null);
        setScreenCaptureSessionId('');
        setActiveCameraName('');
        setNotice('Kết nối Screen Capture đã đóng.');
      });
      track.addEventListener('ended', () => {
        if (screenCaptureStreamRef.current !== stream) return;
        setNotice('Quyền chia sẻ màn hình đã kết thúc.');
        stopScreenCapture();
      }, { once: true });

      const canvas = document.createElement('canvas');
      const context = canvas.getContext('2d', { alpha: false });
      if (!context) throw new Error('Trình duyệt không thể tạo canvas để gửi frame.');
      let lastMediaTime = -1;
      const sendFrame = async () => {
        if (
          screenCaptureBusyRef.current
          || socket.readyState !== WebSocket.OPEN
          || socket.bufferedAmount > 1024 * 1024
          || !isElementFullyVisible(iframe)
          || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA
          || video.videoWidth < 64
          || video.videoHeight < 64
        ) return;
        const scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
        const nextWidth = Math.max(2, Math.floor(video.videoWidth * scale / 2) * 2);
        const nextHeight = Math.max(2, Math.floor(video.videoHeight * scale / 2) * 2);
        if (canvas.width !== nextWidth) canvas.width = nextWidth;
        if (canvas.height !== nextHeight) canvas.height = nextHeight;
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
        screenCaptureBusyRef.current = true;
        let callbackFinished = false;
        const releaseBusy = () => {
          if (!callbackFinished) {
            callbackFinished = true;
            screenCaptureBusyRef.current = false;
          }
        };
        canvas.toBlob((blob) => {
          callbackFinished = true;
          if (!blob || socket.readyState !== WebSocket.OPEN) {
            releaseBusy();
            return;
          }
          socket.send(blob);
        }, 'image/jpeg', 0.78);
        window.setTimeout(() => {
          if (!callbackFinished) releaseBusy();
        }, 1500);
      };
      const framePump = () => {
        const mediaTime = video.currentTime;
        if (typeof video.requestVideoFrameCallback === 'function') {
          video.requestVideoFrameCallback((_now, metadata) => {
            if (metadata.mediaTime === lastMediaTime) return;
            lastMediaTime = metadata.mediaTime;
            sendFrame();
          });
        } else {
          if (mediaTime === lastMediaTime) return;
          lastMediaTime = mediaTime;
          sendFrame();
        }
      };
      framePump();
      screenCapturePumpRef.current = window.setInterval(framePump, 100);
      setNotice('Region Capture đã crop riêng iframe YouTube; YOLO xử lý qua WebSocket.');
    } catch (error) {
      if (socket || stream) releaseBrowserCapture(socket, stream);
      setScreenCaptureActive(false);
      setScreenCaptureTransport(null);
      setScreenCaptureSessionId('');
      setActiveCameraName('');
      const message = error instanceof Error ? error.message : 'Không thể khởi chạy Region Capture.';
      setNotice(error?.name === 'NotAllowedError' ? 'Bạn đã hủy hoặc từ chối quyền chia sẻ tab trình duyệt.' : message);
    } finally {
      setScreenCaptureStarting(false);
    }
  }

  async function stopScreenCapture() {
    const socket = screenCaptureSocketRef.current;
    const stream = screenCaptureStreamRef.current;
    if (!screenCaptureSessionId) {
      if (socket || stream) releaseBrowserCapture(socket, stream);
      setScreenCaptureActive(false);
      setScreenCaptureTransport(null);
      return true;
    }
    try {
      const response = await apiFetch('/api/screen/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: screenCaptureSessionId }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể dừng Screen Capture.');
      if (result.status === 'stopped' || socket) {
        if (socket || stream) releaseBrowserCapture(socket, stream);
        setScreenCaptureActive(false);
        setScreenCaptureTransport(null);
        setScreenCaptureSessionId('');
        setActiveCameraName('');
        return true;
      }
      setNotice('Đang dừng Screen Capture sau khi hoàn tất khung hình hiện tại.');
      return false;
    } catch (error) {
      if (socket || stream) {
        releaseBrowserCapture(socket, stream);
        setScreenCaptureActive(false);
        setScreenCaptureTransport(null);
        setScreenCaptureSessionId('');
        setActiveCameraName('');
      }
      setNotice(error instanceof Error ? error.message : 'Không thể dừng Screen Capture.');
      return false;
    }
  }

  async function connectIpCamera(event) {
    event.preventDefault();
    if (!ipCameraUrl.trim() || cameraStarting) return;
    if (screenCaptureActive && !(await stopScreenCapture())) return;
    const source = selectedPublicCamera;
    const cameraName = source?.name || 'Camera IP';
    if (source?.type === 'embed') {
      stopCamera();
      setSelectedFile(null);
      setAnalysisResult(null);
      setEmbeddedCamera(source);
      setPlayerPinned(true);
      setPlayerUnlocked(false);
      // Mỗi camera YouTube có mã riêng để ROI của camera này không hiện sang camera khác.
      const sourceCameraId = cameraIdForSource(source);
      setCameraId(sourceCameraId);
      loadCameraConfig({ cameraId: sourceCameraId, silent: true });
      setScreenCaptureFallback(false);
      setActiveCameraName(cameraName);
      setIpCameraUrl('');
      setNotice(`Đang mở player công khai: ${cameraName}. Player nhúng không chạy YOLO.`);
      return;
    }
    setCameraStarting(true);
    stopCamera();
    leaveVideoMode();
    try {
      const response = await apiFetch('/api/camera/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source_url: ipCameraUrl.trim(),
          camera_id: cameraId,
          direction_zones: zonesForRequest(directionZones),
          light_roi: lightRoi ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2] : null,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể kết nối camera IP.');
      setIpCameraConnected(true);
      setActiveCameraName(cameraName);
      setIpCameraUrl('');
      setNotice('Camera IP đã kết nối; YOLO26 đang đọc dữ liệu trực tiếp.');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Không thể kết nối camera IP.');
    } finally {
      setCameraStarting(false);
    }
  }

  async function disconnectIpCamera() {
    setIpCameraConnected(false);
    setEmbeddedCamera(null);
    setScreenCaptureFallback(false);
    setActiveCameraName('');
    setLiveStats(null);
    try {
      await apiFetch('/api/camera/disconnect', { method: 'POST' });
    } catch {
      setNotice('Đã ngắt hiển thị. Backend có thể cần khởi động lại để đóng nguồn camera.');
    }
  }

  async function startCamera() {
    if (screenCaptureActive && !(await stopScreenCapture())) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      setNotice('Trình duyệt không hỗ trợ truy cập camera.');
      return;
    }
    setCameraStarting(true);
    leaveVideoMode();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
      cameraStreamRef.current = stream;
      if (cameraVideoRef.current) {
        cameraVideoRef.current.srcObject = stream;
        await cameraVideoRef.current.play();
      }
      setCameraActive(true);
      setNotice('Camera thật đang hoạt động.');

      const canvas = document.createElement('canvas');
      const interval = window.setInterval(async () => {
        if (cameraBusyRef.current || !cameraVideoRef.current || cameraVideoRef.current.readyState < 2) return;
        cameraBusyRef.current = true;
        try {
          const video = cameraVideoRef.current;
          const targetWidth = 640;
          // Giữ đúng tỉ lệ khung hình (trước đây ép tối thiểu 360px làm méo ảnh).
          const aspect = video.videoWidth > 0 ? video.videoHeight / video.videoWidth : 9 / 16;
          const targetHeight = Math.max(2, Math.round(targetWidth * aspect / 2) * 2);
          canvas.width = targetWidth;
          canvas.height = targetHeight;
          const context = canvas.getContext('2d');
          context.drawImage(video, 0, 0, targetWidth, targetHeight);
          const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.72));
          if (!blob) return;

          const body = new FormData();
          body.append('frame', blob, 'camera-frame.jpg');
          body.append('camera_id', cameraId);
          const response = await apiFetch('/api/camera/analyze', { method: 'POST', body });
          const data = await response.json();
          if (!response.ok) throw new Error(data.detail || 'Không thể phân tích khung hình camera.');

          setLiveDetections(data.detections || []);
          setLiveStats({ count: data.detections?.length || 0, generatedAt: data.generated_at });

          const overlay = cameraCanvasRef.current;
          if (overlay) {
            overlay.width = data.width || targetWidth;
            overlay.height = data.height || targetHeight;
            const overlayContext = overlay.getContext('2d');
            overlayContext.clearRect(0, 0, overlay.width, overlay.height);
            (data.detections || []).forEach((item) => {
              const color = item.direction_state === 'violation' ? '#ef6b5b' : item.direction_state === 'review' ? '#f2c75c' : '#9be06f';
              if (item.trajectory?.length > 1) {
                overlayContext.beginPath();
                overlayContext.moveTo(item.trajectory[0][0], item.trajectory[0][1]);
                item.trajectory.slice(1).forEach(([x, y]) => overlayContext.lineTo(x, y));
                overlayContext.strokeStyle = color;
                overlayContext.lineWidth = 2;
                overlayContext.stroke();
              }
              overlayContext.strokeStyle = color;
              overlayContext.lineWidth = 2;
              overlayContext.strokeRect(item.x1, item.y1, item.x2 - item.x1, item.y2 - item.y1);
              overlayContext.fillStyle = color;
              overlayContext.font = '12px DM Sans, sans-serif';
              const label = `${item.vehicle} #${item.track_id} ${Math.round(item.confidence * 100)}%`;
              const textWidth = overlayContext.measureText(label).width + 8;
              overlayContext.fillRect(item.x1, Math.max(0, item.y1 - 19), textWidth, 18);
              overlayContext.fillStyle = item.direction_state === 'violation' ? '#fff' : '#19332b';
              overlayContext.fillText(label, item.x1 + 4, Math.max(12, item.y1 - 6));
            });
          }
        } catch (error) {
          setNotice(error instanceof Error ? error.message : 'Không thể nhận dữ liệu từ camera.');
        } finally {
          cameraBusyRef.current = false;
        }
      }, 800);
      cameraTimerRef.current = interval;
    } catch (error) {
      stopCamera();
      setNotice(error instanceof Error ? (error.name === 'NotAllowedError' ? 'Bạn đã từ chối quyền truy cập camera.' : error.message) : 'Không thể mở camera.');
    }
  }

  async function cancelAnalysis() {
    if (!analysisJobId) return;
    try {
      const response = await apiFetch(`/api/analysis/${analysisJobId}/cancel`, { method: 'POST' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'Không thể hủy phân tích.');
      setNotice(data.cancelled ? 'Đang hủy phân tích...' : 'Tác vụ đã kết thúc trước khi hủy.');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Không thể hủy phân tích.');
    }
  }

  // Mỗi video bắt đầu với khung hình trống: ROI chiều / vùng làn / vùng đèn của video trước
  // hoặc của camera đã lưu không được mang sang. Cấu hình đã lưu của camera không bị đụng tới.
  function resetVideoZones() {
    setDirectionZones([]);
    setLaneZones([]);
    setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
    setDirectionDrawStage('');
  }

  // Rời chế độ video để chạy nguồn live: hiện lại cấu hình đã lưu của camera (thứ backend sẽ dùng).
  function leaveVideoMode() {
    if (!selectedFile) return;
    setSelectedFile(null);
    setAnalysisResult(null);
    loadCameraConfig({ silent: true });
  }

  function chooseVideo(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!file.type.startsWith('video/')) { setNotice('Vui lòng chọn tệp video hợp lệ.'); return; }
    setSelectedFile({ name: file.name, file, url: URL.createObjectURL(file) });
    resetVideoZones();
    setLightRoi(null);
    setLightRoiSelecting(false);
    setLightRoiDraft(null);
    setUploadState('idle');
    setAnalysisState('idle');
    setAnalysisJobId('');
    setAnalysisResult(null);
    setNotice('Đã chọn video. Tải lên API để chạy YOLO26.');
    event.target.value = '';
  }

  function getLightRoiPoint(event) {
    const content = getVideoContentRect(analysisPreviewVideoRef.current);
    if (!content) return null;
    return {
      x: Math.max(0, Math.min(1, (event.clientX - content.left) / content.width)),
      y: Math.max(0, Math.min(1, (event.clientY - content.top) / content.height)),
    };
  }

  function beginLightRoiSelection(event) {
    if (!lightRoiSelecting || event.button !== 0) return;
    const point = getLightRoiPoint(event);
    if (!point) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const selection = { startX: point.x, startY: point.y, currentX: point.x, currentY: point.y };
    lightRoiDragRef.current = selection;
    setLightRoiDraft(selection);
  }

  function moveLightRoiSelection(event) {
    const selection = lightRoiDragRef.current;
    const point = getLightRoiPoint(event);
    if (!selection || !point) return;
    const next = { ...selection, currentX: point.x, currentY: point.y };
    lightRoiDragRef.current = next;
    setLightRoiDraft(next);
  }

  function finishLightRoiSelection(event) {
    const selection = lightRoiDragRef.current;
    const point = getLightRoiPoint(event);
    if (!selection || !point) return;
    lightRoiDragRef.current = null;
    const roi = {
      x1: Math.min(selection.startX, point.x),
      y1: Math.min(selection.startY, point.y),
      x2: Math.max(selection.startX, point.x),
      y2: Math.max(selection.startY, point.y),
    };
    setLightRoiDraft(null);
    if (roi.x2 - roi.x1 < 0.01 || roi.y2 - roi.y1 < 0.01) {
      setNotice('Vùng đèn quá nhỏ. Hãy khoanh lại khu vực bóng đèn tín hiệu.');
      return;
    }
    setLightRoi(roi);
    setLightRoiSelecting(false);
    setNotice('Đã lưu vùng đèn cho video này. Chạy phân tích lại để nhận diện vượt đèn đỏ.');
  }

  // Nhờ backend tự tìm bóng đèn đỏ trong video đã tải lên.
  async function autoDetectLightRoi() {
    if (!selectedFile?.id) {
      setNotice('Hãy bấm “Tải lên” trước; backend cần file video để tự tìm vùng đèn.');
      return;
    }
    if (lightRoiDetecting) return;
    setLightRoiDetecting(true);
    setLightRoiSelecting(false);
    setLightRoiDraft(null);
    try {
      const response = await apiFetch(`/api/videos/${selectedFile.id}/detect-light`, { method: 'POST' });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể tự tìm vùng đèn.');
      const [x1, y1, x2, y2] = result.light_roi;
      setLightRoi({ x1, y1, x2, y2 });
      setNotice(result.red_seen
        ? `Đã tự tìm vùng đèn đỏ (đèn đỏ ở ${result.red_frames}/${result.sampled_frames} khung mẫu). Kiểm tra khung đỏ trên video rồi chạy phân tích.`
        : 'Đã tìm thấy cột đèn nhưng video không có lúc nào đèn đỏ; vùng đèn được đoán là bóng trên cùng. Hãy kiểm tra lại hoặc khoanh bằng tay.');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Không thể tự tìm vùng đèn.');
    } finally {
      setLightRoiDetecting(false);
    }
  }

  function cancelLightRoiSelection() {
    lightRoiDragRef.current = null;
    setLightRoiDraft(null);
  }

  // Một điểm [x, y] chuẩn hóa vừa được bấm trên khung hình (video tải lên hoặc khung live).
  function handleRoiDrawPoint(point) {
    if (directionDrawStage === 'polygon' || directionDrawStage === 'lane-polygon') {
      setDirectionDraft((current) => ({ ...current, polygon: [...current.polygon, point] }));
    } else if (directionDrawStage === 'direction-start') {
      setDirectionDraft((current) => ({ ...current, directionStart: point }));
      setDirectionDrawStage('direction-end');
    } else if (directionDrawStage === 'direction-end') {
      const zoneId = window.crypto?.randomUUID?.() || `roi-${Date.now()}`;
      const zone = {
        id: zoneId,
        name: directionZoneName.trim() || `Làn ${directionZones.length + 1}`,
        polygon: closePolygon(directionDraft.polygon),
        direction_start: directionDraft.directionStart,
        direction_end: point,
      };
      const next = [...directionZones, zone];
      setDirectionZones(next);
      setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
      setDirectionDrawStage('');
      persistCameraConfig({ directionZones: next }, `Đã thêm và lưu ROI “${zone.name}” cho camera ${cameraId.trim()}.`);
    }
  }

  function handleRoiDrawMove(point) {
    if (directionDrawStage === 'direction-end') {
      setDirectionDraft((current) => ({ ...current, directionEnd: point }));
    }
  }

  // Kéo xong một đỉnh / đầu mũi tên: lưu ngay nếu hình hợp lệ.
  function handleRoiEditEnd(zones) {
    if (!zones.every(zoneIsValid)) {
      setNotice('ROI vừa chỉnh chưa hợp lệ nên chưa lưu: polygon không được thẳng hàng và mũi tên cần hai đầu khác nhau.');
      return;
    }
    persistCameraConfig({ directionZones: zones }, `Đã lưu ROI vừa chỉnh cho camera ${cameraId.trim()}.`);
  }

  // Khung hình đang dùng để vẽ ROI: khung live (Screen Capture / camera IP) hoặc video tải lên.
  function roiSurfaceReady() {
    return Boolean(liveFrameRef.current?.naturalWidth || analysisPreviewVideoRef.current?.videoWidth);
  }

  function handleAnalysisVideoPointerDown(event) {
    if (event.button !== 0 || directionDrawStage) return;
    beginLightRoiSelection(event);
  }

  function handleAnalysisVideoPointerMove(event) {
    if (directionDrawStage) return;
    moveLightRoiSelection(event);
  }

  function beginDirectionZoneDrawing() {
    if (!roiSurfaceReady()) {
      setNotice('Hãy tải video lên hoặc bật Screen Capture / camera IP để vẽ ROI trực tiếp trên khung hình.');
      return;
    }
    setLightRoiSelecting(false);
    setLightRoiDraft(null);
    lightRoiDragRef.current = null;
    setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
    setDirectionDrawStage('polygon');
    setNotice('Bấm lần lượt ít nhất 3 điểm trên khung hình để vẽ polygon cho một hướng lưu thông.');
  }

  function finishDirectionPolygon() {
    if (directionDraft.polygon.length < 3) {
      setNotice('ROI polygon cần ít nhất 3 điểm. Hãy thêm điểm trên video trước khi tiếp tục.');
      return;
    }
    setDirectionDrawStage('direction-start');
    setNotice('Chọn điểm bắt đầu của mũi tên, sau đó chọn điểm kết thúc theo chiều lưu thông hợp lệ.');
  }

  function cancelDirectionZoneDrawing() {
    setDirectionDrawStage('');
    setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
  }

  function beginLaneZoneDrawing() {
    if (!roiSurfaceReady()) {
      setNotice('Hãy tải video lên hoặc bật Screen Capture / camera IP để vẽ vùng làn trực tiếp trên khung hình.');
      return;
    }
    if (!laneClasses.length) {
      setNotice('Chọn ít nhất một loại xe được phép đi trong làn.');
      return;
    }
    setLightRoiSelecting(false);
    setLightRoiDraft(null);
    lightRoiDragRef.current = null;
    setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
    setDirectionDrawStage('lane-polygon');
    setNotice('Bấm lần lượt ít nhất 3 điểm trên video để vẽ polygon của làn.');
  }

  function finishLanePolygon() {
    if (directionDraft.polygon.length < 3) {
      setNotice('Vùng làn cần ít nhất 3 điểm.');
      return;
    }
    const lane = {
      name: laneName.trim() || `Làn ${laneZones.length + 1}`,
      polygon: directionDraft.polygon,
      allowed_classes: laneClasses,
    };
    const next = [...laneZones, lane];
    setLaneZones(next);
    setDirectionDraft({ polygon: [], directionStart: null, directionEnd: null });
    setDirectionDrawStage('');
    persistCameraConfig({ laneZones: next }, `Đã thêm và lưu vùng làn “${lane.name}” cho camera ${cameraId.trim()}.`);
  }

  function toggleLaneClass(value) {
    setLaneClasses((current) => (current.includes(value) ? current.filter((item) => item !== value) : [...current, value]));
  }

  async function loadCameraConfig(options = {}) {
    // Gắn làm onClick nên tham số có thể là sự kiện chuột: chỉ nhận các khóa đã biết.
    const silent = options?.silent === true;
    const normalizedCameraId = (typeof options?.cameraId === 'string' ? options.cameraId : cameraId).trim();
    if (!CAMERA_ID_PATTERN.test(normalizedCameraId)) {
      if (!silent) setNotice('Mã camera chỉ được chứa chữ, số, dấu chấm, gạch ngang, gạch dưới hoặc hai chấm.');
      return;
    }
    setCameraConfigLoading(true);
    try {
      const response = await apiFetch(`/api/camera/config?camera_id=${encodeURIComponent(normalizedCameraId)}`);
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể tải cấu hình camera.');
      setDirectionZones(result.direction_zones || []);
      setDirectionSettings(normalizeDirectionSettings(result.direction_settings));
      setLaneZones(result.lane_zones || []);
      const roi = result.light_roi;
      setLightRoi(roi ? { x1: roi[0], y1: roi[1], x2: roi[2], y2: roi[3] } : null);
      if (!silent) setNotice(result.updated_at ? `Đã tải cấu hình camera ${normalizedCameraId}.` : `Camera ${normalizedCameraId} chưa có cấu hình đã lưu.`);
    } catch (error) {
      if (!silent) setNotice(error instanceof Error ? error.message : 'Không thể tải cấu hình camera.');
    } finally {
      setCameraConfigLoading(false);
    }
  }

  async function saveCameraConfig() {
    if (directionDrawStage) {
      setNotice('Hoàn tất hoặc hủy thao tác vẽ ROI trước khi lưu cấu hình.');
      return;
    }
    await persistCameraConfig({}, '', true);
  }

  // Ghi cấu hình camera xuống backend. `changes` cho phép lưu ngay giá trị vừa đổi (state React
  // chưa kịp cập nhật). Backend áp dụng cho cả phiên live đang chạy. Trả về true nếu đã lưu.
  async function persistCameraConfig(changes = {}, successNotice = '', explicit = false) {
    if (selectedFile && !explicit) {
      // Đang làm việc với video tải lên: vùng vẽ chỉ áp dụng cho video này, không ghi vào camera.
      setNotice('Đã cập nhật vùng cho video này. Vùng chỉ dùng cho lần phân tích video đang mở, không lưu sang video khác.');
      return true;
    }
    const normalizedCameraId = cameraId.trim();
    if (!CAMERA_ID_PATTERN.test(normalizedCameraId)) {
      setNotice('Mã camera chỉ được chứa chữ, số, dấu chấm, gạch ngang, gạch dưới hoặc hai chấm.');
      return false;
    }
    const zones = changes.directionZones ?? directionZones;
    const lanes = changes.laneZones ?? laneZones;
    setCameraConfigSaving(true);
    try {
      const response = await apiFetch('/api/camera/config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          camera_id: normalizedCameraId,
          direction_zones: zones,
          direction_settings: directionSettings,
          light_roi: lightRoi ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2] : null,
          lane_zones: lanes,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể lưu cấu hình camera.');
      setNotice(successNotice || `Đã lưu ${result.direction_zones.length} ROI chiều và ${(result.lane_zones || []).length} vùng làn cho camera ${normalizedCameraId}.`);
      return true;
    } catch (error) {
      setNotice(`Chưa lưu được cấu hình: ${error instanceof Error ? error.message : 'lỗi không xác định'}. Bấm “Lưu cấu hình” để thử lại.`);
      return false;
    } finally {
      setCameraConfigSaving(false);
    }
  }

  // Xóa là xóa hẳn: bỏ khỏi giao diện và lưu ngay, để ROI không quay lại khi tải lại trang
  // hoặc khi backend dùng cấu hình đã lưu của camera.
  function deleteDirectionZone(zoneId) {
    const next = directionZones.filter((zone) => zone.id !== zoneId);
    setDirectionZones(next);
    persistCameraConfig({ directionZones: next }, `Đã xóa ROI chiều. Camera ${cameraId.trim()} còn ${next.length} ROI chiều.`);
  }

  function deleteLaneZone(index) {
    const next = laneZones.filter((_, itemIndex) => itemIndex !== index);
    setLaneZones(next);
    persistCameraConfig({ laneZones: next }, `Đã xóa vùng làn. Camera ${cameraId.trim()} còn ${next.length} vùng làn.`);
  }

  function deleteAllZones() {
    setDirectionZones([]);
    setLaneZones([]);
    persistCameraConfig({ directionZones: [], laneZones: [] }, `Đã xóa toàn bộ ROI chiều và vùng làn của camera ${cameraId.trim()}.`);
  }

  async function uploadVideo() {
    if (!selectedFile || uploadState === 'uploading') return;
    setUploadState('uploading');
    const body = new FormData();
    body.append('file', selectedFile.file);
    try {
      const response = await apiFetch('/api/videos', { method: 'POST', body });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể tải video lên máy chủ.');
      setSelectedFile((current) => current ? { ...current, id: result.id } : current);
      setUploadState('uploaded');
      setNotice(result.duplicate
        ? `Video này đã có trên máy chủ (${result.filename}); dùng lại bản cũ.`
        : `Đã lưu ${result.filename}. Có thể bắt đầu phân tích YOLO26.`);
    } catch (error) {
      setUploadState('error');
      setNotice(error instanceof Error ? error.message : 'Không thể kết nối API tải video.');
    }
  }

  function openLibraryVideo(video) {
    setSelectedFile({ name: video.filename, id: video.id, url: apiMediaUrl(`/api/videos/${video.id}/file`) });
    resetVideoZones();
    setLightRoi(null);
    setLightRoiSelecting(false);
    setLightRoiDraft(null);
    setUploadState('uploaded');
    setAnalysisState('idle');
    setAnalysisJobId('');
    setAnalysisResult(null);
    setNotice(`Đã mở ${video.filename} từ thư viện. Có thể chạy phân tích ngay.`);
    document.getElementById('camera-workspace')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function startAnalysis() {
    if (!selectedFile?.id || analysisState === 'queued' || analysisState === 'running') return;
    setAnalysisState('queued');
    setAnalysisProgress(0);
    setAnalysisResult(null);
    try {
      const response = await apiFetch(`/api/videos/${selectedFile.id}/analyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          camera_id: cameraId,
          allowed_direction: allowedDirection,
          line_position: linePosition,
          // Video: chỉ dùng đúng những vùng đang vẽ trên giao diện, không lấy cấu hình camera đã lưu.
          use_saved_config: false,
          direction_zones: directionZones,
          lane_zones: laneZones,
          direction_settings: directionSettings,
          debug: directionDebug,
          red_light_both_directions: redLightBothDirections,
          light_roi: lightRoi
            ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2]
            : null,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể bắt đầu phân tích YOLO.');
      setAnalysisJobId(result.job_id);
      setNotice('Đã xếp hàng xử lý YOLO26 + ByteTrack.');
    } catch (error) {
      setAnalysisState('failed');
      setNotice(error instanceof Error ? error.message : 'Không thể bắt đầu phân tích video.');
    }
  }

  async function exportExcelReport() {
    try {
      const response = await apiFetch('/api/reports.xlsx');
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Không thể tạo báo cáo Excel.');
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = 'traffic-analysis.xlsx';
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Không thể tải báo cáo Excel.');
    }
  }

  async function submitGradioStyleAnalysis() {
    if (!selectedFile) {
      setNotice('Hãy chọn video giao thông trước khi gửi.');
      return;
    }
    if (analysisState === 'queued' || analysisState === 'running') return;

    setUploadState('uploading');
    setAnalysisState('queued');
    setAnalysisProgress(0);
    setAnalysisResult(null);

    try {
      let videoId = selectedFile.id;
      if (!videoId) {
        const uploadBody = new FormData();
        uploadBody.append('file', selectedFile.file);
        const uploadResponse = await apiFetch('/api/videos', {
          method: 'POST',
          body: uploadBody,
        });
        const uploadResult = await uploadResponse.json();
        if (!uploadResponse.ok) throw new Error(uploadResult.detail || 'Không thể tải video lên máy chủ.');
        videoId = uploadResult.id;
        setSelectedFile((current) => current ? { ...current, id: videoId } : current);
        setUploadState('uploaded');
      }

      const response = await apiFetch(`/api/videos/${videoId}/analyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          camera_id: cameraId,
          allowed_direction: allowedDirection,
          line_position: linePosition,
          // Video: chỉ dùng đúng những vùng đang vẽ trên giao diện, không lấy cấu hình camera đã lưu.
          use_saved_config: false,
          direction_zones: directionZones,
          lane_zones: laneZones,
          direction_settings: directionSettings,
          debug: directionDebug,
          red_light_both_directions: redLightBothDirections,
          light_roi: lightRoi
            ? [lightRoi.x1, lightRoi.y1, lightRoi.x2, lightRoi.y2]
            : null,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Không thể bắt đầu phân tích YOLO.');
      setAnalysisJobId(result.job_id);
      setNotice('Đã gửi video vào hàng chờ YOLO26 + ByteTrack.');
    } catch (error) {
      setUploadState(selectedFile.id ? 'uploaded' : 'error');
      setAnalysisState('failed');
      setNotice(error instanceof Error ? error.message : 'Không thể phân tích video.');
    }
  }

  function clearGradioStyleAnalysis() {
    setSelectedFile(null);
    setUploadState('idle');
    setAnalysisState('idle');
    setAnalysisProgress(0);
    setAnalysisJobId('');
    setAnalysisResult(null);
    setLightRoi(null);
    setLightRoiDraft(null);
    setLightRoiSelecting(false);
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
        <a className="brand" href="#overview" aria-label="AI Traffic Monitor, trang tổng quan">
          <span className="brand-mark"><TrafficCone size={21} strokeWidth={2.2} /></span>
          <span className="brand-name">traffic<span>mind</span><small>INTELLIGENCE PLATFORM</small></span>
        </a>
        <div className="workspace-label">TRUNG TÂM ĐIỀU HÀNH</div>
        <nav className="main-nav" aria-label="Điều hướng chính">
          {navItems.map(({ label, icon: Icon, count, target }) => <button key={label} className={`nav-item ${activeNav === label ? 'nav-active' : ''}`} aria-current={activeNav === label ? 'page' : undefined} onClick={() => { setActiveNav(label); setMenuOpen(false); document.getElementById(target)?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}><Icon size={18} /><span>{label}</span>{count && <small>{count}</small>}</button>)}
        </nav>
        <div className="sidebar-divider" />
        <div className="workspace-label">HỆ THỐNG</div>
        <button className="nav-item" onClick={() => { setActiveNav('Camera'); setMenuOpen(false); document.getElementById('camera')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}><Settings2 size={18} /><span>Cấu hình</span></button>
        <div className="sidebar-spacer" />
        <div className="sidebar-status"><span className="pulse-dot" /><div><strong>{apiState === 'online' ? 'API đang hoạt động' : 'Chưa kết nối API'}</strong><small>{apiState === 'online' ? (aiAvailable ? 'YOLO26 sẵn sàng' : 'Chưa cài bộ xử lý AI') : 'localhost:8000 không khả dụng'}</small></div><Ellipsis size={18} /></div>
        <button className="profile" type="button" onClick={() => setNotice('Phiên cục bộ hiện không yêu cầu tài khoản; cấu hình truy cập nằm trong TRAFFIC_API_TOKEN.')}><span className="avatar">AD</span><span><strong>Quản trị viên</strong><small>Điều hành giao thông</small></span><ChevronDown size={16} /></button>
      </aside>
      {menuOpen && <button className="sidebar-backdrop" aria-label="Đóng menu" onClick={() => setMenuOpen(false)} />}

      <main className="main-content" id="overview">
        <header className="topbar">
          <button className="mobile-menu icon-button" aria-label="Mở menu" onClick={() => setMenuOpen(!menuOpen)}><Menu size={20} /></button>
          <div className="breadcrumbs">Trung tâm điều hành <span>/</span> <strong>{activeNav}</strong></div>
          <div className="topbar-actions"><div className="system-live"><span className="pulse-dot" />{apiState === 'online' ? 'API ONLINE' : 'API OFFLINE'}</div><button className="icon-button help-button" aria-label="Trợ giúp" onClick={() => setNotice('Thống kê và danh sách sự kiện chỉ lấy từ các video đã phân tích. Mọi ứng viên AI cần được con người xác minh.')}><CircleHelp size={18} /></button><div className="top-date"><Clock3 size={15} /> {new Intl.DateTimeFormat('vi-VN', { dateStyle: 'medium' }).format(new Date())}</div>{auth?.onLogout && <button type="button" className="camera-live-button logout-button" onClick={auth.onLogout} title={`Đăng xuất ${auth.username}`}>Đăng xuất</button>}</div>
        </header>

        <div className="page-wrap">
          <section className="page-heading">
            <div><div className="eyebrow"><span /> GIÁM SÁT GIAO THÔNG THÔNG MINH</div><h1>{activeNav === 'Phân tích video' ? 'TrafficMind · Phân tích video' : activeNav === 'Camera' ? 'Giám sát camera trực tiếp' : activeNav === 'Vi phạm' ? 'Sự kiện cần rà soát' : activeNav === 'Thống kê' ? 'Thống kê vận hành' : 'Tổng quan vận hành'}</h1><p>{activeNav === 'Phân tích video' ? 'Tải video giao thông, chạy YOLO26 và xem kết quả phân tích.' : activeNav === 'Camera' ? 'Theo dõi nguồn live, YOLO26 và trạng thái ByteTrack theo thời gian thực.' : 'Theo dõi lưu lượng và sự kiện giao thông tại các nút camera.'}</p></div>
            <div className="heading-actions"><button className="button button-secondary" onClick={exportExcelReport}><Download size={16} /> Xuất Excel</button><button className="button button-primary" onClick={() => inputRef.current?.click()}><Upload size={16} /> Tải video lên</button><input ref={inputRef} type="file" accept="video/*" hidden onChange={chooseVideo} /></div>
          </section>

          {activeNav === 'Phân tích video' ? (
            <section className="dashboard-video-analysis" aria-label="Phân tích video giao thông">
              <div className="dashboard-analysis-grid">
                <div className="dashboard-analysis-left">
                  <article className="gradio-panel gradio-source-panel">
                    <div className="gradio-panel-label">Video giao thông</div>
                    {selectedFile ? (
                      <video ref={analysisPreviewVideoRef} className="gradio-video" src={analysisResult ? apiMediaUrl(analysisResult.annotated_video_url) : selectedFile.url} controls aria-label={`Video giao thông ${selectedFile.name}`} />
                    ) : (
                      <button className="gradio-dropzone" type="button" onClick={() => inputRef.current?.click()}>
                        <span className="gradio-upload-icon"><Upload size={31} strokeWidth={1.7} /></span>
                        <strong>Drop Video Here</strong>
                        <span>- or -</span>
                        <span className="gradio-upload-link">Click to Upload</span>
                      </button>
                    )}
                    {selectedFile && <button className="gradio-upload-toolbar" type="button" onClick={() => inputRef.current?.click()} aria-label="Tải video khác"><Upload size={14} /></button>}
                  </article>
                  <article className="gradio-panel gradio-controls-panel">
                    <label className="gradio-field"><span>Hướng hợp lệ</span>
                      <select value={allowedDirection} onChange={(event) => setAllowedDirection(event.target.value)} disabled={analysisState === 'queued' || analysisState === 'running'}>
                        <option value="down">down</option><option value="up">up</option><option value="left">left</option><option value="right">right</option>
                      </select>
                    </label>
                    <label className="gradio-field gradio-range-field">
                      <div className="gradio-range-heading"><span>Vị trí vạch</span><div>
                        <input aria-label="Vị trí vạch phần trăm" type="number" min="10" max="90" value={Math.round(linePosition * 100)} onChange={(event) => setLinePosition(Math.min(0.9, Math.max(0.1, Number(event.target.value) / 100)))} disabled={analysisState === 'queued' || analysisState === 'running'} />
                        <button type="button" aria-label="Làm mới vị trí vạch" onClick={() => setLinePosition(0.6)}><RotateCcw size={14} /></button>
                      </div></div>
                      <input className="gradio-range" type="range" min="0.1" max="0.9" step="0.01" value={linePosition} onChange={(event) => setLinePosition(Number(event.target.value))} disabled={analysisState === 'queued' || analysisState === 'running'} />
                      <div className="gradio-range-limits"><span>0.1</span><span>0.9</span></div>
                    </label>
                    <DirectionSettingsPanel settings={directionSettings} onChange={setDirectionSettings} debug={directionDebug} onDebugChange={setDirectionDebug} disabled={analysisState === 'queued' || analysisState === 'running'} />
                    {directionZones.length === 0 && <div className="video-roi-help">Video này chưa có ROI chiều nên sẽ không kiểm tra đi ngược chiều. Mở video ở mục Tổng quan/Camera để vẽ ROI và vector trước khi chạy.</div>}
                    <div className="gradio-actions">
                      <button type="button" className="gradio-button gradio-button-clear" onClick={clearGradioStyleAnalysis}>Clear</button>
                      <button type="button" className="gradio-button gradio-button-submit" onClick={submitGradioStyleAnalysis} disabled={!aiAvailable || !selectedFile || analysisState === 'queued' || analysisState === 'running'}>
                        {analysisState === 'queued' || analysisState === 'running' ? `Đang xử lý ${analysisProgress}%` : 'Submit'}
                      </button>
                    </div>
                  </article>
                </div>
                <div className="dashboard-analysis-right">
                  <article className="gradio-panel gradio-output-panel">
                    <div className="gradio-panel-label">Video đã xử lý</div>
                    {analysisResult?.annotated_video_url ? <video className="gradio-video" src={apiMediaUrl(analysisResult.annotated_video_url)} controls aria-label="Video đã phân tích" /> : <div className="gradio-output-placeholder"><span className="gradio-empty-icon"><FileVideo2 size={24} strokeWidth={1.5} /></span></div>}
                  </article>
                  <article className="gradio-panel gradio-result-panel">
                    <div className="gradio-panel-label">Kết quả phân tích</div>
                    {analysisResult && <DirectionDebugTable result={analysisResult.result} />}
                    {analysisResult
                      ? <pre className="gradio-json">{JSON.stringify(analysisResult, null, 2)}</pre>
                      : <div className="gradio-output-placeholder gradio-code-placeholder"><span className="gradio-empty-icon gradio-code-icon"><span>&lt;/&gt;</span></span></div>}
                  </article>
                  <button type="button" className="gradio-flag-button" onClick={() => setNotice(analysisResult ? 'Đã đánh dấu kết quả để rà soát.' : 'Chưa có kết quả để đánh dấu.')}>{analysisResult ? 'Flagged' : 'Flag'}</button>
                </div>
              </div>
            </section>
          ) : (
            <>
          <div className="demo-notice"><span className="notice-mark"><AlertTriangle size={16} /></span><span><strong>Kết quả AI cần được xác minh</strong> · Thống kê bên dưới là tổng hợp từ video đã phân tích, không phải kết luận pháp lý. Tính năng cần model/vùng cấu hình sẽ không phát sinh kết quả nếu chưa được cấu hình.</span><button aria-label="Thông tin kết quả AI" onClick={() => setNotice('Sự kiện AI là ứng viên để con người rà soát; độ chính xác phụ thuộc camera, model và cấu hình vùng.')}><CircleHelp size={16} /></button></div>

          <section className="metrics-grid" aria-label="Chỉ số giao thông">
            <MetricCard title={liveCameraActive ? 'Phương tiện trong camera' : 'Track phương tiện'} value={screenCaptureActive ? String(screenCaptureStats?.count ?? 0) : liveCameraActive ? String(liveStats?.count ?? 0) : Number(summary.vehicles || 0).toLocaleString('vi-VN')} note={liveCameraActive ? 'đang thấy trực tiếp' : `${summary.analysis_runs || 0} video đã phân tích`} icon={Activity} tone="green" trend={liveCameraActive ? 'live' : undefined} />
            <MetricCard title="Sự kiện cần rà soát" value={Number(summary.violations || 0).toLocaleString('vi-VN')} note="từ kết quả AI" icon={AlertTriangle} tone="coral" />
            <MetricCard title="Tỷ lệ sự kiện / lượt qua vạch" value={reviewRate} note="chỉ số tham khảo" icon={ChartNoAxesCombined} tone="amber" />
            <MetricCard title="Camera trực tiếp" value={`${liveCameraActive ? 1 : Number(summary.cameras_online || 0)}/${summary.cameras_total || 1}`} note={liveCameraActive ? 'nguồn live đã kết nối' : 'đang kết nối backend'} icon={Camera} tone="blue" />
          </section>

          <section className="overview-grid" id="traffic-stats">
            <article className="panel traffic-panel">
              <div className="panel-heading"><div><h2>Lưu lượng phương tiện</h2><p>Lượt track đã cắt qua vạch đếm</p></div></div>
              <div className="chart-summary"><strong>{Number(summary.vehicles_crossed || 0).toLocaleString('vi-VN')}</strong><span>lượt ghi nhận</span></div>
              <div className="chart-empty">{summary.analysis_runs ? `Tổng hợp thực tế từ ${summary.analysis_runs} video đã phân tích.` : 'Chưa có dữ liệu. Tải video lên và chạy phân tích để bắt đầu ghi nhận.'}</div>
            </article>

            <article className="panel category-panel">
              <div className="panel-heading"><div><h2>Phân loại sự kiện</h2><p>Từ các kết quả AI đã lưu</p></div><button className="icon-button small-icon" aria-label="Thông tin sự kiện" onClick={() => setNotice('Phân loại lấy từ kết quả phân tích thực tế.') }><Ellipsis size={19} /></button></div>
              <div className="category-total"><strong>{Number(summary.violations || 0).toLocaleString('vi-VN')}</strong><span>sự kiện</span></div>
              <div className="category-list">{categories.length ? categories.map((item) => <div className="category-row" key={item.label}><div className="category-label"><span className="category-dot" style={{ backgroundColor: item.color }} />{item.label}<strong>{item.count}</strong></div><div className="bar-track"><span style={{ width: item.width, backgroundColor: item.color }} /></div></div>) : <div className="category-empty">Chưa có sự kiện để phân loại</div>}</div>
              <button className="text-link" onClick={() => { setActiveNav('Vi phạm'); document.getElementById('event-history')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}>Xem tất cả sự kiện <ArrowUpRight size={14} /></button>
            </article>
          </section>

          <section className="lower-grid">
            <article className="panel camera-panel camera-workspace" id="camera-workspace">
              <div className="panel-heading camera-heading"><div><div className="camera-title"><span className="live-dot" />CAM 01 <span className="camera-separator">/</span> {embeddedCamera?.name || (screenCapturePending ? 'Screen Capture' : ipCameraConnected ? activeCameraName : 'Camera trực tiếp')}</div><p>{embeddedCamera ? screenCaptureActive ? `Player YouTube · ${screenCaptureTransport === 'region' ? 'Region Capture + WebSocket' : 'MSS dự phòng'}` : 'Player công khai · 0511.vn / YouTube' : screenCapturePending ? 'MSS · vùng màn hình được chọn · YOLO26 + ByteTrack' : ipCameraConnected ? `Luồng ${publicCameraSources.find((camera) => camera.name === activeCameraName)?.provider || 'IP'} · YOLO26 + ByteTrack` : 'Chọn camera, Screen Capture hoặc nhập URL IP/RTSP'}</p></div><div className="camera-controls">{embeddedCamera && <a className="camera-live-button camera-source-open" href={`https://www.youtube.com/watch?v=${embeddedCamera.url.split('/embed/')[1].split('?')[0]}`} target="_blank" rel="noreferrer" aria-label="Mở camera trên YouTube"><ExternalLink size={12} />YouTube</a>}{embeddedCamera && <button className="camera-live-button" aria-pressed={playerPinned} onClick={() => setPlayerPinned((current) => !current)} title={playerPinned ? 'Đưa player về lại vị trí trong trang' : 'Neo player cố định ở đáy cửa sổ, không trôi khi cuộn'}>{playerPinned ? 'Bỏ ghim' : 'Ghim player'}</button>}<button className="camera-live-button" disabled={cameraStarting || screenCapturePending || ipCameraConnected || Boolean(embeddedCamera)} onClick={cameraActive ? stopCamera : startCamera}>{cameraActive ? 'Ngắt webcam' : cameraStarting ? 'Đang mở...' : 'Webcam'}</button>{(ipCameraConnected || embeddedCamera) && <button className="camera-live-button" disabled={screenCaptureActive} onClick={disconnectIpCamera}>{embeddedCamera ? 'Ngắt player' : 'Ngắt IP'}</button>}</div></div>
              {!ipCameraConnected && <form className="screen-capture-controls" onSubmit={startScreenCapture}>
                <div className="screen-capture-row">
                  {(!embeddedCamera || screenCaptureFallback) && <>
                    <label>Màn hình<select aria-label="Màn hình cần chụp" value={screenMonitorIndex} onChange={changeScreenMonitor} disabled={screenCapturePending || screenMonitors.length === 0}><option value="">Chọn màn hình</option>{screenMonitors.map((monitor) => <option key={monitor.index} value={monitor.index}>Màn hình {monitor.index} · {monitor.width}×{monitor.height}</option>)}</select></label>
                    <button className="camera-live-button screen-select-button" type="button" onClick={chooseScreenRegion} disabled={!screenCaptureAvailable || !selectedScreenMonitor || screenCaptureStarting || screenSelectionLoading}>{screenSelectionLoading ? 'Đang chụp màn hình...' : screenRegion ? 'Chọn lại vùng' : 'Chọn vùng MSS'}</button>
                  </>}
                  {embeddedCamera && screenCaptureAvailable && !screenCaptureActive && <button className="camera-live-button screen-select-button" type="button" onClick={autoLocateYoutubeRegion} disabled={screenAutoLocating || screenCaptureStarting || screenSelectionLoading || cameraStarting} title="Tự xác định màn hình và vùng pixel của player YouTube rồi chạy YOLO26 qua MSS, không cần khoanh tay">{screenAutoLocating ? 'Đang tìm khung...' : 'Tự tìm khung YouTube (MSS)'}</button>}
                  <label title="Vạch đếm vuông góc với chiều này. Vượt đèn đỏ chỉ tính xe cắt vạch theo đúng chiều đã chọn.">Chiều xe chạy<select aria-label="Trục vạch đếm Screen Capture" value={allowedDirection} onChange={(event) => setAllowedDirection(event.target.value)} disabled={screenCapturePending}><option value="down">Xe đi từ trên xuống ↓</option><option value="up">Xe đi từ dưới lên ↑</option><option value="right">Xe đi trái sang phải →</option><option value="left">Xe đi phải sang trái ←</option></select></label>
                  <label>Vạch %<input aria-label="Vị trí vạch đếm Screen Capture" type="number" min="10" max="90" value={Math.round(linePosition * 100)} onChange={(event) => setLinePosition(Math.min(0.9, Math.max(0.1, Number(event.target.value) / 100)))} disabled={screenCapturePending} /></label>
                  {embeddedCamera && !screenCaptureFallback
                    ? <button className={`camera-live-button ${screenCaptureActive ? 'screen-stop-button' : 'screen-start-button'}`} type="button" onClick={startYoutubeScreenCapture} disabled={screenCaptureStarting || cameraStarting} title={!aiAvailable ? 'Cần backend FastAPI và Ultralytics hoạt động để chạy nhận diện.' : undefined}>{screenCaptureActive ? 'Dừng Screen Capture' : screenCaptureStarting ? 'Đang khởi chạy...' : 'Tự động nhận diện khung YouTube'}</button>
                    : screenCaptureActive
                      ? <button className="camera-live-button screen-stop-button" type="button" onClick={stopScreenCapture}>Dừng Screen Capture</button>
                      : <button className="camera-live-button screen-start-button" type="submit" disabled={!screenCaptureAvailable || !selectedScreenMonitor || !screenRegion || screenRegionNeedsReselect || screenCaptureStarting || cameraStarting}>{screenCaptureStarting ? 'Đang khởi chạy...' : 'Bắt đầu Screen Capture'}</button>}
                </div>
                {screenRegion && <div className={`screen-capture-region ${screenRegionNeedsReselect ? 'screen-region-stale' : ''}`}>Màn hình {screenMonitorIndex} · X: {screenRegion.x} · Y: {screenRegion.y} · Width: {screenRegion.width} · Height: {screenRegion.height} pixel vật lý{screenRegionNeedsReselect ? ' · cần chọn lại' : ''}</div>}
                {embeddedCamera && !screenCaptureFallback && youtubeFrameBounds && <div className="screen-capture-region">Iframe · viewport CSS: X {youtubeFrameBounds.x} · Y {youtubeFrameBounds.y} · {youtubeFrameBounds.width}×{youtubeFrameBounds.height} px · khung {youtubeFrameBounds.pixelWidth}×{youtubeFrameBounds.pixelHeight} device px · DPR {youtubeFrameBounds.devicePixelRatio.toFixed(2)}{youtubeFrameBounds.visible ? '' : ' · tạm dừng ngoài vùng hiển thị'}</div>}
                <div className="screen-capture-help">{embeddedCamera && !screenCaptureFallback ? 'Tự crop toàn bộ iframe YouTube; tọa độ viewport và DPR cập nhật theo scroll/resize. Chỉ gửi frame khi iframe hiển thị, không crop preview YOLO.' : screenCaptureSetupError || (screenCaptureAvailable ? embeddedCamera ? 'MSS: bấm “Tự tìm khung YouTube (MSS)” để hệ thống tự xác định vùng (player nháy màu khoảng nửa giây), hoặc khoanh vùng trên snapshot. Khi iframe cuộn/đổi kích thước, MSS đồng bộ theo tọa độ màn hình và tạm dừng nếu iframe khuất.' : 'MSS: kéo khoanh vùng trên ảnh màn hình. Tọa độ pixel vật lý được khóa ngay khi thả chuột; chỉ đổi lại bằng nút Chọn lại vùng.' : 'Screen Capture cần MSS, Ultralytics và quyền truy cập desktop trong backend.')}</div>
              </form>}
              {!ipCameraConnected && !embeddedCamera && !screenCaptureActive && <form className="camera-source-controls" onSubmit={connectIpCamera}><select aria-label="Camera giao thông công khai" value={selectedPublicCamera?.url || ''} onChange={(event) => setIpCameraUrl(event.target.value)} disabled={cameraStarting || cameraActive || screenCapturePending}><option value="">Chọn camera công khai</option>{publicCameraSources.map((camera) => <option key={camera.url} value={camera.url}>{camera.name}</option>)}</select><input type="password" autoComplete="off" value={ipCameraUrl} onChange={(event) => setIpCameraUrl(event.target.value)} placeholder="rtsp://camera.local/stream hoặc https://.../live.m3u8" aria-label="URL camera RTSP, HLS hoặc HTTP" title="Ưu tiên luồng trực tiếp RTSP / HLS (.m3u8) / HTTP mà bạn có quyền dùng: backend đọc thẳng khung hình gốc, không dính giao diện trình phát" disabled={cameraStarting || cameraActive || screenCapturePending} /><button className="camera-live-button" type="submit" disabled={cameraStarting || cameraActive || screenCapturePending || (!aiAvailable && selectedPublicCamera?.type !== 'embed') || !ipCameraUrl.trim()}>{cameraStarting ? 'Đang kết nối...' : selectedPublicCamera?.type === 'embed' ? 'Mở camera' : 'Kết nối IP'}</button></form>}
              <div className="camera-source-note">{embeddedCamera ? <>Nguồn: <a href={embeddedCamera.sourcePage} target="_blank" rel="noreferrer">0511.vn</a> · <a href={`https://www.youtube.com/watch?v=${embeddedCamera.url.split('/embed/')[1].split('?')[0]}`} target="_blank" rel="noreferrer">YouTube</a>{screenCaptureActive && screenCaptureTransport === 'region' ? ' · CropTarget theo khung iframe' : screenCaptureActive && screenRegion ? ` · MSS màn hình ${screenMonitorIndex}: (${screenRegion.x}, ${screenRegion.y}) ${screenRegion.width}×${screenRegion.height}` : ''}</> : screenCaptureActive && screenRegion ? `MSS màn hình ${screenMonitorIndex}: (${screenRegion.x}, ${screenRegion.y}) ${screenRegion.width}×${screenRegion.height}` : ipCameraConnected ? 'Nguồn camera do người vận hành kết nối' : <>Danh sách camera từ <a href="https://camera.0511.vn/camera.html" target="_blank" rel="noreferrer">0511.vn</a> · Nếu có quyền dùng luồng RTSP/HLS trực tiếp của camera, hãy nhập URL đó: YOLO nhận khung hình gốc, không qua trình phát YouTube.</>}</div>
              <div className="direction-config">
                <div className="direction-config-row">
                  <label>Mã camera<input aria-label="Mã camera cấu hình" value={cameraId} onChange={(event) => setCameraId(event.target.value)} placeholder="camera-01" maxLength={128} /></label>
                  <button type="button" className="camera-live-button" onClick={loadCameraConfig} disabled={cameraConfigLoading || cameraConfigSaving}><FolderOpen size={12} />{cameraConfigLoading ? 'Đang tải...' : 'Tải cấu hình'}</button>
                  <button type="button" className="camera-live-button" onClick={saveCameraConfig} disabled={cameraConfigLoading || cameraConfigSaving || Boolean(directionDrawStage)}><Save size={12} />{cameraConfigSaving ? 'Đang lưu...' : 'Lưu cấu hình'}</button>
                </div>
                <div className="direction-config-row">
                  <label>Tên ROI<input aria-label="Tên ROI hướng lưu thông" value={directionZoneName} onChange={(event) => setDirectionZoneName(event.target.value)} maxLength={80} /></label>
                  <button type="button" className="camera-live-button direction-draw-button" onClick={beginDirectionZoneDrawing} disabled={Boolean(directionDrawStage)}><PencilLine size={12} />Vẽ ROI chiều</button>
                  {directionDrawStage === 'polygon' && <button type="button" className="camera-live-button" onClick={finishDirectionPolygon}>Hoàn tất polygon</button>}
                  {directionDrawStage && <button type="button" className="camera-live-button" onClick={cancelDirectionZoneDrawing}>Hủy vẽ</button>}
                  {!directionDrawStage && (directionZones.length > 0 || laneZones.length > 0) && <button type="button" className="camera-live-button screen-stop-button" onClick={deleteAllZones} disabled={cameraConfigSaving} title="Xóa và lưu ngay: mọi ROI chiều và vùng làn của camera này"><Trash2 size={12} />Xóa tất cả vùng</button>}
                </div>
                <DirectionSettingsPanel settings={directionSettings} onChange={setDirectionSettings} debug={directionDebug} onDebugChange={setDirectionDebug} disabled={analysisState === 'queued' || analysisState === 'running'} />
                {directionZones.length > 0 && <div className="direction-zone-list">{directionZones.map((zone) => <div className="direction-zone-item" key={zone.id}><span><i />{zone.name} · vector đã cấu hình</span><button type="button" aria-label={`Xóa ROI ${zone.name}`} onClick={() => deleteDirectionZone(zone.id)} disabled={cameraConfigSaving}><Trash2 size={12} /></button></div>)}</div>}
                <div className="direction-config-row">
                  <label>Tên làn<input aria-label="Tên vùng làn" value={laneName} onChange={(event) => setLaneName(event.target.value)} maxLength={80} /></label>
                  <span className="lane-class-options" role="group" aria-label="Loại xe được phép trong làn">{LANE_CLASS_OPTIONS.map((option) => <label key={option.value}><input type="checkbox" checked={laneClasses.includes(option.value)} onChange={() => toggleLaneClass(option.value)} disabled={Boolean(directionDrawStage)} />{option.label}</label>)}</span>
                  <button type="button" className="camera-live-button direction-draw-button" onClick={beginLaneZoneDrawing} disabled={Boolean(directionDrawStage)}><PencilLine size={12} />Vẽ vùng làn</button>
                  {directionDrawStage === 'lane-polygon' && <button type="button" className="camera-live-button" onClick={finishLanePolygon}>Hoàn tất vùng làn</button>}
                </div>
                {laneZones.length > 0 && <div className="direction-zone-list">{laneZones.map((zone, index) => <div className="direction-zone-item lane-zone-item" key={`lane-${index}-${zone.name}`}><span><i />{zone.name} · chỉ {zone.allowed_classes.map((value) => LANE_CLASS_OPTIONS.find((option) => option.value === value)?.label || value).join(', ')}</span><button type="button" aria-label={`Xóa vùng làn ${zone.name}`} onClick={() => deleteLaneZone(index)} disabled={cameraConfigSaving}><Trash2 size={12} /></button></div>)}</div>}
                <div className="direction-config-help">{directionDrawStage === 'lane-polygon' ? 'Bấm các đỉnh của vùng làn trên video (ít nhất 3 điểm), rồi bấm Hoàn tất vùng làn. Xe không thuộc loại được chọn đi vào làn sẽ bị ghi nhận "Đi sai làn".' : directionDrawStage === 'polygon' ? 'Bấm các đỉnh polygon trên video, ít nhất 3 điểm; tránh bao gồm khu vực giao lộ/quay đầu.' : directionDrawStage === 'direction-start' ? 'Bấm điểm bắt đầu của mũi tên, sau đó chọn điểm kết thúc theo chiều lưu thông hợp lệ.' : directionDrawStage === 'direction-end' ? 'Bấm điểm kết thúc theo hướng xe được phép đi.' : 'Chỉnh ROI: kéo các chấm tròn ở đỉnh polygon hoặc hai đầu mũi tên ngay trên khung hình; bấm đúp đỉnh để xóa, bấm đúp cạnh để thêm đỉnh. Thêm, chỉnh và xóa vùng đều được lưu ngay theo mã camera (nút thùng rác xóa hẳn vùng đó). Vùng giao lộ hoặc quay đầu nên được loại khỏi ROI để tránh cảnh báo nhầm.'}</div>
              </div>
              <div className="camera-stage-grid">
              <div className="camera-stage source-stage">
                <div className="camera-stage-heading"><span>NGUỒN CAMERA</span><strong className={liveCameraActive ? 'status-live' : ''}>{liveCameraActive ? 'ĐANG HOẠT ĐỘNG' : 'CHƯA KẾT NỐI'}</strong></div>
              <div className={`camera-frame ${screenCapturePinned ? 'camera-frame-pinned' : ''}`}>
                {embeddedCamera ? <>
                  <CctvBar channel="CAM 01" name={embeddedCamera.name} tone="live" status="LIVE · YOUTUBE">
                    <button type="button" className="cctv-button" aria-pressed={playerUnlocked} onClick={() => setPlayerUnlocked((current) => !current)} title={playerUnlocked ? 'Khóa lại: chuột không còn tác động vào player' : 'Tạm cho phép dùng chuột trong player (chọn chất lượng, bấm phát). Tự khóa lại sau 20 giây.'}>{playerUnlocked ? 'KHÓA LẠI' : 'TƯƠNG TÁC'}</button>
                  </CctvBar>
                  <div className="cctv-view">
                    <iframe ref={youtubePlayerRef} className="public-camera-player" src={youtubeEmbedUrl(embeddedCamera.url, window.location.origin)} title={embeddedCamera.name} allow="autoplay; encrypted-media" referrerPolicy="strict-origin-when-cross-origin" tabIndex={-1} />
                    {!playerUnlocked && <div className="player-shield" aria-hidden="true" />}
                  </div>
                </> : screenCaptureActive ? <><img ref={liveFrameRef} className="ip-camera-frame" src={screenCaptureFrameUrl || undefined} alt="Khung hình màn hình đã được YOLO và ByteTrack phân tích" /><RoiOverlay targetRef={liveFrameRef} zones={directionZones} laneZones={laneZones} draft={directionDraft} drawStage={directionDrawStage} onDrawPoint={handleRoiDrawPoint} onDrawMove={handleRoiDrawMove} onZonesChange={setDirectionZones} onEditEnd={handleRoiEditEnd} /><div className="video-mode-badge"><Activity size={13} /> YOLO26 · SCREEN CAPTURE · {screenCaptureStats?.count || 0} XE · {screenCaptureStats?.fps || 0} FPS · {screenCaptureStats?.violations || 0} SỰ KIỆN</div></> : ipCameraConnected ? <><img ref={liveFrameRef} className="ip-camera-frame" src={ipCameraFrameUrl || undefined} alt="Khung hình camera IP trực tiếp đã gắn nhãn nhận diện" /><RoiOverlay targetRef={liveFrameRef} zones={directionZones} laneZones={laneZones} draft={directionDraft} drawStage={directionDrawStage} onDrawPoint={handleRoiDrawPoint} onDrawMove={handleRoiDrawMove} onZonesChange={setDirectionZones} onEditEnd={handleRoiEditEnd} /><div className="video-mode-badge"><Activity size={13} /> YOLO26 · CAMERA IP {liveStats ? `· ${liveStats.count} phương tiện` : ''}</div></> : cameraActive ? <><video ref={cameraVideoRef} className="camera-live-video" autoPlay muted playsInline aria-label="Luồng camera trực tiếp" /><canvas ref={cameraCanvasRef} className="camera-live-overlay" /><div className="video-mode-badge"><Activity size={13} /> YOLO26 · WEBCAM {liveStats ? `· ${liveStats.count} phương tiện` : ''}</div></> : selectedFile ? <><video
                  ref={analysisPreviewVideoRef}
                  className={`video-preview ${lightRoiSelecting || directionDrawStage ? 'video-roi-selecting' : ''}`}
                  src={analysisResult ? apiMediaUrl(analysisResult.annotated_video_url) : selectedFile.url}
                  controls={!lightRoiSelecting && !directionDrawStage}
                  aria-label={`${analysisResult ? 'Video đã phân tích' : 'Xem trước video'} ${selectedFile.name}`}
                  onLoadedMetadata={() => setVideoLayoutVersion((version) => version + 1)}
                  onPointerDown={handleAnalysisVideoPointerDown}
                  onPointerMove={handleAnalysisVideoPointerMove}
                  onPointerUp={finishLightRoiSelection}
                  onPointerCancel={cancelLightRoiSelection}
                /><div className="video-mode-badge"><FileVideo2 size={13} /> {analysisResult ? 'YOLO26 + BYTETRACK · ĐÃ PHÂN TÍCH' : 'XEM TRƯỚC · CHƯA PHÂN TÍCH AI'}</div>{(lightRoi || lightRoiDraft) && <div
                  className={`video-roi-box ${lightRoiDraft ? 'video-roi-draft' : ''}`}
                  style={(() => {
                    const video = analysisPreviewVideoRef.current;
                    const content = getVideoContentRect(video);
                    const frame = video?.parentElement?.getBoundingClientRect();
                    const roi = lightRoiDraft
                      ? {
                          x1: Math.min(lightRoiDraft.startX, lightRoiDraft.currentX),
                          y1: Math.min(lightRoiDraft.startY, lightRoiDraft.currentY),
                          x2: Math.max(lightRoiDraft.startX, lightRoiDraft.currentX),
                          y2: Math.max(lightRoiDraft.startY, lightRoiDraft.currentY),
                        }
                      : lightRoi;
                    if (!content || !frame || !roi) return {};
                    return {
                      left: `${content.left - frame.left + roi.x1 * content.width}px`,
                      top: `${content.top - frame.top + roi.y1 * content.height}px`,
                      width: `${(roi.x2 - roi.x1) * content.width}px`,
                      height: `${(roi.y2 - roi.y1) * content.height}px`,
                    };
                  })()}
                />}<RoiOverlay targetRef={analysisPreviewVideoRef} zones={directionZones} laneZones={laneZones} draft={directionDraft} drawStage={directionDrawStage} onDrawPoint={handleRoiDrawPoint} onDrawMove={handleRoiDrawMove} onZonesChange={setDirectionZones} onEditEnd={handleRoiEditEnd} /></> : <>
                  <div className="camera-empty-state">
                    <div className="camera-empty-icon"><Camera size={30} /></div>
                    <strong>Chưa có nguồn camera</strong>
                    <span>Kết nối webcam, RTSP hoặc chọn Screen Capture để bắt đầu giám sát</span>
                  </div>
                  <div className="camera-overlay"><span><span className="live-dot" /> CHƯA KẾT NỐI</span><span>CAMERA THỰC</span></div>
                  <div className="camera-caption"><span><Camera size={14} /> Chưa có luồng dữ liệu</span><span>Chỉ hiển thị dữ liệu thật</span></div>
                </>}
              </div>
              </div>
              <video ref={screenCaptureVideoRef} className="screen-capture-source" muted playsInline aria-hidden="true" tabIndex={-1} />
              {screenCaptureActive && embeddedCamera && <div className="camera-stage result-stage"><div className="camera-stage-heading"><span>KẾT QUẢ YOLO26</span><strong className="status-live">{screenCaptureStats?.fps || 0} FPS</strong></div><div className={`screen-capture-preview ${screenCapturePinned ? 'screen-capture-preview-pinned' : ''}`}><CctvBar channel="AI" name="YOLO26 + ByteTrack" tone="ai" status={`${screenCaptureStats?.device || '...'} · ${screenCaptureStats?.count || 0} XE · ${screenCaptureStats?.fps || 0} FPS · ${screenCaptureStats?.violations || 0} SỰ KIỆN`} /><div className="cctv-view"><img ref={liveFrameRef} className="ip-camera-frame" src={screenCaptureFrameUrl || undefined} alt="Khung video đã được YOLO và ByteTrack phân tích" /><RoiOverlay targetRef={liveFrameRef} zones={directionZones} laneZones={laneZones} draft={directionDraft} drawStage={directionDrawStage} onDrawPoint={handleRoiDrawPoint} onDrawMove={handleRoiDrawMove} onZonesChange={setDirectionZones} onEditEnd={handleRoiEditEnd} /></div></div></div>}
              </div>
              {screenCaptureActive && <div className="screen-capture-stats"><span>{screenCaptureStats?.tracks || 0} track tích lũy</span><span>{screenCaptureStats?.crossed || 0} xe qua vạch</span>{screenCaptureTransport === 'mss' && screenCaptureStats?.visible === false && <strong>Đang tạm dừng: iframe khuất hoặc ngoài màn hình đã chọn</strong>}<strong>{screenCaptureStats?.violations || 0} sự kiện cần rà soát</strong>{screenCaptureEvents.slice(-3).reverse().map((item, index) => <span key={`${item.track_id}-${item.type}-${index}`}>{item.type} · {item.vehicle} #{item.track_id}</span>)}</div>}
              {selectedFile && <div className="selected-video">
                <div className="selected-video-file"><FileVideo2 size={16} /><span title={selectedFile.name}>{selectedFile.name}</span><button aria-label="Đóng video đã chọn" onClick={() => { setSelectedFile(null); setLightRoi(null); setLightRoiSelecting(false); setLightRoiDraft(null); setUploadState('idle'); setAnalysisJobId(''); setAnalysisResult(null); setAnalysisState('idle'); }}><X size={15} /></button></div>
                <div className="analysis-controls">
                  <label title="Vạch đếm vuông góc với chiều này. Vượt đèn đỏ chỉ tính xe cắt vạch theo đúng chiều đã chọn.">Chiều xe chạy<select value={allowedDirection} onChange={(event) => setAllowedDirection(event.target.value)} disabled={analysisState === 'queued' || analysisState === 'running'}><option value="down">Xe đi từ trên xuống ↓</option><option value="up">Xe đi từ dưới lên ↑</option><option value="right">Xe đi trái sang phải →</option><option value="left">Xe đi phải sang trái ←</option></select></label>
                  <label className="line-control">Vạch đếm {Math.round(linePosition * 100)}%<input type="range" min="0.2" max="0.8" step="0.01" value={linePosition} onChange={(event) => setLinePosition(Number(event.target.value))} disabled={analysisState === 'queued' || analysisState === 'running'} /></label>
                  <button className="upload-video-button video-roi-button" type="button" onClick={() => { setLightRoiSelecting((current) => !current); setLightRoiDraft(null); lightRoiDragRef.current = null; }} disabled={analysisState === 'queued' || analysisState === 'running'}>{lightRoiSelecting ? 'Hủy khoanh vùng' : lightRoi ? 'Chọn lại vùng đèn' : 'Khoanh vùng đèn'}</button>
                  <button className="upload-video-button video-roi-button" type="button" onClick={autoDetectLightRoi} disabled={!aiAvailable || lightRoiDetecting || analysisState === 'queued' || analysisState === 'running'} title="Backend tự nhận diện cột đèn và bóng đèn đỏ trong video đã tải lên">{lightRoiDetecting ? 'Đang tìm đèn...' : 'Tự tìm vùng đèn'}</button>
                  {lightRoi && <label className="red-light-both" title="Bật khi hai chiều xe cùng chịu một pha đèn: xe cắt vạch theo chiều ngược lại trong lúc đèn đỏ cũng bị ghi nhận. Nên đặt vạch đếm ngay phía sau vạch dừng, không đặt trùng chỗ xe đang dừng chờ."><input type="checkbox" checked={redLightBothDirections} onChange={(event) => setRedLightBothDirections(event.target.checked)} disabled={analysisState === 'queued' || analysisState === 'running'} />Đèn đỏ cả hai chiều</label>}
                  {lightRoi && <button className="upload-video-button" type="button" onClick={() => setLightRoi(null)} disabled={analysisState === 'queued' || analysisState === 'running'}>Xóa vùng đèn</button>}
                  <button className="upload-video-button" disabled={uploadState === 'uploading' || uploadState === 'uploaded'} onClick={uploadVideo}>{uploadState === 'uploaded' ? <><Check size={12} /> Đã tải lên</> : uploadState === 'uploading' ? 'Đang tải...' : <><Upload size={12} /> Tải lên</>}</button>
                  {uploadState === 'uploaded' && <button className="analyze-button" disabled={!aiAvailable || analysisState === 'queued' || analysisState === 'running'} onClick={startAnalysis}>{analysisState === 'queued' || analysisState === 'running' ? <><LoaderCircle className="spin" size={13} /> {analysisProgress}%</> : <><Play size={13} /> Chạy YOLO26</>}</button>}
                </div>
                {lightRoiSelecting && <div className="video-roi-help">Kéo chuột thành một ô nhỏ ôm sát riêng bóng ĐÈN ĐỎ (bóng trên cùng), không lấy cả cột đèn, biển hiệu hay bầu trời. Nên tua video tới lúc đèn đỏ rồi mới khoanh.</div>}
                {!lightRoi && !lightRoiSelecting && <div className="video-roi-help">Chưa chọn vùng đèn. Nếu cần kiểm tra vượt đèn đỏ: bấm “Tự tìm vùng đèn” (sau khi tải lên), hoặc “Khoanh vùng đèn” rồi kéo một ô nhỏ ôm sát bóng đèn đỏ.</div>}
                {analysisState === 'queued' || analysisState === 'running' ? <div className="analysis-progress"><span>{analysisState === 'queued' ? 'Đang chờ xử lý' : 'YOLO26 + ByteTrack đang phân tích'}</span><progress max="100" value={analysisProgress} />{analysisJobId && <button type="button" className="upload-video-button" onClick={cancelAnalysis}>Hủy</button>}</div> : null}
                {analysisResult && <div className="analysis-results"><div className="analysis-result-heading"><strong>{analysisResult.result.vehicles_crossed} xe qua vạch</strong><span>{analysisResult.result.vehicles_detected} track · {analysisResult.result.processing_fps} FPS</span>{analysisResult.result.vehicles_by_class && <span title="Mỗi phương tiện tính một lần theo loại xuất hiện nhiều nhất; bỏ qua nhận diện chập chờn dưới 12 khung">Đếm {analysisResult.result.vehicles_counted} xe: {analysisResult.result.vehicles_by_class.car} ô tô · {analysisResult.result.vehicles_by_class.motorcycle} xe máy · {analysisResult.result.vehicles_by_class.bus} xe buýt · {analysisResult.result.vehicles_by_class.truck} xe tải</span>}<span className="review-tag">{analysisResult.result.violation_candidates.length} cần rà soát</span></div>{analysisResult.result.violation_candidates.slice(0, 3).map((event) => <div className="candidate-row" key={`${event.track_id}-${event.frame}`}>{event.type} · {event.vehicle} #{event.track_id} · {event.time_seconds}s</div>)}{analysisResult.result.feature_status?.red_light === 'requires_roi' && <div className="video-roi-help">Kết quả này chưa kiểm tra đèn đỏ vì chưa cấu hình vùng đèn.</div>}{analysisResult.result.feature_status?.red_light === 'configured' && !analysisResult.result.violation_candidates.some((event) => event.type === 'Vượt đèn đỏ') && <div className="video-roi-help">Không ghi nhận vượt đèn đỏ. Vượt đèn đỏ chỉ tính xe cắt vạch đếm theo “Chiều xe chạy” đã chọn trong lúc vùng đèn đang đỏ: hãy kiểm tra chiều xe chạy và đặt vạch đếm ngay phía sau vạch dừng (xe phải chạy hẳn qua vạch mới được tính).</div>}{analysisResult.result.feature_status?.wrong_way === 'requires_roi' && <div className="video-roi-help">Chưa kiểm tra đi ngược chiều: hãy vẽ và lưu ít nhất một ROI có vector hướng cho camera.</div>}<DirectionDebugTable result={analysisResult.result} />{analysisResult.result.direction_review_tracks?.length > 0 && <div className="video-roi-help">{analysisResult.result.direction_review_tracks.length} track có chuyển động không rõ hướng; đã giữ trạng thái cần rà soát, không tính là vi phạm.</div>}<a href={apiMediaUrl(analysisResult.annotated_video_url)} target="_blank" rel="noreferrer">Mở video kết quả <ArrowUpRight size={13} /></a></div>}
              </div>}
            </article>

            <article className="panel activity-panel">
              <div className="panel-heading"><div><h2>Sự kiện gần đây</h2><p>{violations.length ? `${Number(summary.violations || 0).toLocaleString('vi-VN')} sự kiện đã lưu` : 'Chưa có sự kiện'}</p></div><button className="icon-button small-icon" aria-label="Thông tin sự kiện" onClick={() => setNotice('Sự kiện live và video phân tích đều được lưu để con người rà soát.') }><Ellipsis size={19} /></button></div>
              <div className="activity-list">{violations.length ? violations.slice(0, 4).map((item) => <div className="activity-item" key={item.id}><span className={`activity-icon ${item.color}`}><AlertTriangle size={15} /></span><div className="activity-copy"><strong>{item.type}</strong><span>{item.vehicle} · {item.camera}</span></div><time>{item.time}</time></div>) : <div className="activity-empty"><ShieldCheck size={20} /><span>Chưa có sự kiện mới</span><small>Chạy camera live hoặc tải video để bắt đầu phân tích.</small></div>}</div>
              <button className="text-link" onClick={() => setActiveNav('Vi phạm')}>Mở lịch sử vi phạm <ArrowUpRight size={14} /></button>
            </article>
          </section>
            </>
          )}

          {activeNav !== 'Phân tích video' && (
          <>
          <VideoLibraryPanel
            refreshKey={historyRefreshKey}
            busyVideoId={analysisState === 'queued' || analysisState === 'running' ? selectedFile?.id : null}
            onSelect={openLibraryVideo}
            onNotice={setNotice}
            onDeleted={(videoId) => {
              if (selectedFile?.id === videoId) {
                setSelectedFile(null);
                setUploadState('idle');
                setAnalysisResult(null);
              }
              refreshHistory().catch(() => {});
            }}
          />
          <EventHistoryPanel
            refreshKey={historyRefreshKey}
            eventTypes={Object.keys(summary.events_by_type || {})}
            reviewSummary={summary.review}
            onOpenVideo={setSelectedEvent}
            onExportExcel={exportExcelReport}
            onNotice={setNotice}
            onReviewed={() => { refreshHistory().catch(() => {}); }}
          />
          <footer className="page-footer"><span>TrafficMind · Dữ liệu cục bộ từ video phân tích</span><span>{aiAvailable ? 'YOLO26 + ByteTrack sẵn sàng' : 'YOLO chưa khả dụng'} <span className="footer-dot" /></span></footer>
          </>
          )}
        </div>
      </main>
      {screenMarker && <div className="screen-locate-marker" aria-hidden="true" style={{ left: `${screenMarker.left}px`, top: `${screenMarker.top}px`, width: `${screenMarker.width}px`, height: `${screenMarker.height}px`, background: screenMarker.color }} />}
      {selectedEvent && <EventVideoModal key={selectedEvent.event_id} event={selectedEvent} onClose={() => setSelectedEvent(null)} />}
      {screenSelectionOpen && <div className="screen-selection-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeScreenSelection(); }}>
        <section className="screen-selection-dialog" role="dialog" aria-modal="true" aria-labelledby="screen-selection-title">
          <div className="screen-selection-heading">
            <div><h2 id="screen-selection-title">Chọn vùng camera</h2><p>Màn hình {screenMonitorIndex} · kéo chuột bao quanh riêng khung video livestream.</p></div>
            <button type="button" className="screen-selection-close" aria-label="Đóng chọn vùng" onClick={closeScreenSelection}><X size={18} /></button>
          </div>
          {screenSelectionLoading ? <div className="screen-selection-loading">Đang chụp màn hình thật bằng MSS…</div> : screenSelectionImageUrl && <div className="screen-selection-canvas-wrap">
            <div className="screen-selection-stage">
              <img
                ref={screenSelectionImageRef}
                className="screen-selection-image"
                src={screenSelectionImageUrl}
                alt={`Ảnh chụp màn hình ${screenMonitorIndex}; kéo để chọn vùng video`}
                draggable="false"
                onLoad={(event) => {
                  const { naturalWidth, naturalHeight } = event.currentTarget;
                  setScreenSelectionDimensions((current) => current ? {
                    ...current,
                    width: naturalWidth,
                    height: naturalHeight,
                  } : current);
                }}
                onPointerDown={beginScreenRegionSelection}
                onPointerMove={moveScreenRegionSelection}
                onPointerUp={finishScreenRegionSelection}
                onPointerCancel={cancelScreenRegionSelection}
              />
              {screenSelectionRect && screenSelectionDimensions && <div
                className="screen-selection-rect"
                style={{
                  left: `${Math.min(screenSelectionRect.startX, screenSelectionRect.currentX) / screenSelectionDimensions.width * 100}%`,
                  top: `${Math.min(screenSelectionRect.startY, screenSelectionRect.currentY) / screenSelectionDimensions.height * 100}%`,
                  width: `${Math.abs(screenSelectionRect.currentX - screenSelectionRect.startX) / screenSelectionDimensions.width * 100}%`,
                  height: `${Math.abs(screenSelectionRect.currentY - screenSelectionRect.startY) / screenSelectionDimensions.height * 100}%`,
                }}
              />}
            </div>
          </div>}
          {screenSelectionRect && <div className="screen-selection-coordinates">X {Math.round(Math.min(screenSelectionRect.startX, screenSelectionRect.currentX))} · Y {Math.round(Math.min(screenSelectionRect.startY, screenSelectionRect.currentY))} · {Math.round(Math.abs(screenSelectionRect.currentX - screenSelectionRect.startX))} × {Math.round(Math.abs(screenSelectionRect.currentY - screenSelectionRect.startY))} px</div>}
          {screenSelectionError && <div className="screen-selection-error" role="alert">{screenSelectionError}</div>}
          <div className="screen-selection-actions">
            <span>Ảnh được ánh xạ từ pixel vật lý của màn hình; tọa độ đã bù Windows DPI Scaling.</span>
            <div><button type="button" className="camera-live-button" onClick={closeScreenSelection}>Hủy</button><button type="button" className="camera-live-button screen-start-button" disabled={!screenRegion || screenRegionNeedsReselect || screenSelectionLoading} onClick={() => { closeScreenSelection(); setNotice('Đã xác nhận vùng. Bấm Bắt đầu Screen Capture để chạy YOLO.'); }}>Xác nhận vùng</button></div>
          </div>
        </section>
      </div>}
      {notice && <div className="toast" role="status"><span><AlertTriangle size={17} /></span>{notice}<button aria-label="Đóng thông báo" onClick={() => setNotice('')}><X size={16} /></button></div>}
    </div>
  );
}

export default App;