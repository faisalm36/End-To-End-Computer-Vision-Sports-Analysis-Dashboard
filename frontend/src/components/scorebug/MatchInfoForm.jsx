import { useEffect, useState } from 'react';
import { btn, focusRing } from '../classes';

const PERIODS = ['1H', '2H', 'ET', 'PEN'];

/**
 * Compact editor for match-info.json fields used by the burned-in scorebug bar.
 */
export default function MatchInfoForm({ value, onSave, saving = false }) {
  const [draft, setDraft] = useState(value);
  const [msg, setMsg] = useState(null);
  const [err, setErr] = useState(null);

  useEffect(() => {
    setDraft(value);
  }, [value]);

  if (!draft) return null;

  const set = (key, v) => setDraft((d) => ({ ...d, [key]: v }));

  const submit = async (e) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      await onSave({
        ...draft,
        home_short: String(draft.home_short || '').slice(0, 4),
        away_short: String(draft.away_short || '').slice(0, 4),
        home_score: Math.max(0, parseInt(draft.home_score, 10) || 0),
        away_score: Math.max(0, parseInt(draft.away_score, 10) || 0),
        clock_offset_s: Math.max(0, parseInt(draft.clock_offset_s, 10) || 0),
      });
      setMsg('Saved');
    } catch (ex) {
      setErr(ex?.data?.detail || ex?.message || 'Could not save match info');
    }
  };

  const field =
    'w-full rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 font-sans text-sm text-fg ' + focusRing;

  return (
    <form onSubmit={submit} className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4" data-match-info-form>
      <label className="block text-caption text-fg-muted">
        Home
        <input className={`${field} mt-1`} maxLength={4} value={draft.home_short || ''} onChange={(e) => set('home_short', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Away
        <input className={`${field} mt-1`} maxLength={4} value={draft.away_short || ''} onChange={(e) => set('away_short', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Home colour
        <input className={`${field} mt-1`} type="color" value={draft.home_color || '#1d4ed8'} onChange={(e) => set('home_color', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Away colour
        <input className={`${field} mt-1`} type="color" value={draft.away_color || '#dc2626'} onChange={(e) => set('away_color', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Home score
        <input className={`${field} mt-1`} type="number" min={0} value={draft.home_score ?? 0} onChange={(e) => set('home_score', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Away score
        <input className={`${field} mt-1`} type="number" min={0} value={draft.away_score ?? 0} onChange={(e) => set('away_score', e.target.value)} />
      </label>
      <label className="block text-caption text-fg-muted">
        Period
        <select className={`${field} mt-1`} value={draft.period || '1H'} onChange={(e) => set('period', e.target.value)}>
          {PERIODS.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>
      <label className="block text-caption text-fg-muted">
        Clock offset (s)
        <input
          className={`${field} mt-1`}
          type="number"
          min={0}
          value={draft.clock_offset_s ?? 0}
          onChange={(e) => set('clock_offset_s', e.target.value)}
        />
      </label>
      <div className="flex items-end gap-2 sm:col-span-2 lg:col-span-4">
        <button type="submit" disabled={saving} className={btn.secondary}>
          {saving ? 'Saving…' : 'Save match info'}
        </button>
        {msg && (
          <p role="status" className="text-caption text-fg-muted">
            {msg}
          </p>
        )}
        {err && (
          <p role="alert" className="text-caption text-red-400">
            {err}
          </p>
        )}
      </div>
    </form>
  );
}
