import { Bug, RotateCcw } from 'lucide-react';
import { DEFAULT_DIRECTION_SETTINGS, DIRECTION_SETTING_FIELDS } from './directionSettings.js';

// Thanh chỉnh tham số phát hiện đi ngược chiều + công tắc chế độ Debug.
export default function DirectionSettingsPanel({ settings, onChange, debug, onDebugChange, disabled = false }) {
  return (
    <div className="direction-settings" role="group" aria-label="Tham số phát hiện đi ngược chiều">
      <div className="direction-settings-heading">
        <strong>Đi ngược chiều</strong>
        <label className="direction-debug-toggle" title="Vẽ Track ID, quỹ đạo, vector thực tế, góc lệch và lý do chưa xác nhận lên video kết quả">
          <input type="checkbox" checked={debug} onChange={(event) => onDebugChange(event.target.checked)} disabled={disabled} />
          <Bug size={12} /> Debug
        </label>
        <button type="button" className="direction-settings-reset" onClick={() => onChange({ ...DEFAULT_DIRECTION_SETTINGS })} disabled={disabled} title="Đặt lại mặc định"><RotateCcw size={12} /> Mặc định</button>
      </div>
      <div className="direction-settings-grid">
        {DIRECTION_SETTING_FIELDS.map((field) => (
          <label key={field.key} title={field.hint}>
            <span>{field.label}<b>{settings[field.key]}{field.unit}</b></span>
            <input
              type="range"
              aria-label={field.label}
              min={field.min}
              max={field.max}
              step={field.step}
              value={settings[field.key]}
              disabled={disabled}
              onChange={(event) => onChange({ ...settings, [field.key]: Number(event.target.value) })}
            />
          </label>
        ))}
      </div>
    </div>
  );
}
