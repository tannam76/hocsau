import { LoaderCircle, LockKeyhole, TrafficCone } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { UNAUTHORIZED_EVENT, apiFetch } from '../../api.js';

function LoginScreen({ onLoggedIn, initialError }) {
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(initialError || '');
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);
    setError('');
    try {
      const response = await apiFetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Đăng nhập thất bại.');
      setPassword('');
      onLoggedIn(result.username);
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : 'Không kết nối được backend.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="login-shell">
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand"><span className="brand-mark"><TrafficCone size={21} strokeWidth={2.2} /></span><span>traffic<strong>mind</strong></span></div>
        <h1>Đăng nhập</h1>
        <p>Dữ liệu camera và sự kiện chỉ dành cho người vận hành.</p>
        <label>Tên đăng nhập<input autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required maxLength={128} /></label>
        <label>Mật khẩu<input type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required maxLength={512} autoFocus /></label>
        {error && <div className="login-error" role="alert">{error}</div>}
        <button type="submit" disabled={submitting || !password}>{submitting ? <LoaderCircle className="spin" size={14} /> : <LockKeyhole size={14} />} Đăng nhập</button>
      </form>
    </main>
  );
}

// Kiểm tra phiên trước khi hiện ứng dụng. Backend chưa cấu hình mật khẩu/token thì vào thẳng.
export default function AuthGate({ children }) {
  const [state, setState] = useState({ status: 'checking', username: null, passwordLogin: false, error: '' });

  const check = useCallback(async (error = '') => {
    try {
      const response = await apiFetch('/api/auth/me');
      if (!response.ok) throw new Error('me');
      const me = await response.json();
      setState({
        status: !me.auth_required || me.authenticated ? 'ready' : 'login',
        username: me.username,
        passwordLogin: me.password_login,
        error,
      });
    } catch {
      // Backend chưa chạy: vẫn mở giao diện, ứng dụng tự hiện trạng thái API OFFLINE.
      setState({ status: 'ready', username: null, passwordLogin: false, error: '' });
    }
  }, []);

  useEffect(() => { check(); }, [check]);

  useEffect(() => {
    const onUnauthorized = () => { check('Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.'); };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [check]);

  const logout = useCallback(async () => {
    try {
      await apiFetch('/api/auth/logout', { method: 'POST' });
    } finally {
      check();
    }
  }, [check]);

  if (state.status === 'checking') {
    return <main className="login-shell"><LoaderCircle className="spin" size={22} /></main>;
  }
  if (state.status === 'login') {
    if (!state.passwordLogin) {
      return (
        <main className="login-shell">
          <div className="login-card">
            <h1>Cần token API</h1>
            <p>Backend đang bật TRAFFIC_API_TOKEN nhưng chưa cấu hình mật khẩu đăng nhập. Hãy đặt TRAFFIC_ADMIN_PASSWORD_HASH (xem README) hoặc cấu hình VITE_API_TOKEN cho môi trường cục bộ.</p>
          </div>
        </main>
      );
    }
    return <LoginScreen initialError={state.error} onLoggedIn={() => check()} />;
  }
  return children({ username: state.username, onLogout: state.username ? logout : null });
}
