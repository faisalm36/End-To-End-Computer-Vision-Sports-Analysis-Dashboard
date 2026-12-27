import { useCallback, useEffect, useState } from 'react';
import {
  createHighlight,
  deleteHighlight,
  highlightClipSrc,
  listHighlightSuggestions,
  listHighlights,
} from '../../lib/api';
import { formatTime } from '../../lib/tracking';
import { btn, card, focusRing, label } from '../classes';

function parseTime(v) {
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

export default function HighlightPlaylist({ trackId, durationSec = null, demo = false }) {
  const [clips, setClips] = useState([]);
  const [suggestions, setSuggestions] = useState([]);
  const [startT, setStartT] = useState('0');
  const [endT, setEndT] = useState('3');
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [playing, setPlaying] = useState(null);

  const refresh = useCallback(async () => {
    if (demo || trackId == null) return;
    try {
      const [list, sug] = await Promise.all([
        listHighlights(trackId),
        listHighlightSuggestions(trackId).catch(() => []),
      ]);
      setClips(Array.isArray(list) ? list : []);
      setSuggestions(Array.isArray(sug) ? sug : []);
    } catch (err) {
      setError(err?.message || 'Couldn’t load highlights.');
    }
  }, [trackId, demo]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const save = async (range) => {
    const a = parseTime(range?.start_t ?? startT);
    const b = parseTime(range?.end_t ?? endT);
    if (a == null || b == null || b <= a) {
      setError('Set a start and end time (end must be after start).');
      return;
    }
    if (durationSec != null && a >= durationSec) {
      setError('Start is past the end of the video.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const clip = await createHighlight(trackId, {
        start_t: a,
        end_t: durationSec != null ? Math.min(b, durationSec) : b,
        title: title.trim() || range?.label || undefined,
        kind: range?.kind || 'manual',
      });
      setClips((c) => [clip, ...c]);
      setTitle('');
      setPlaying(clip);
    } catch (err) {
      setError(err?.message || 'Couldn’t save highlight.');
    } finally {
      setBusy(false);
    }
  };

  const remove = async (h) => {
    await deleteHighlight(h.highlight_id).catch(() => {});
    setClips((c) => c.filter((x) => x.highlight_id !== h.highlight_id));
    if (playing?.highlight_id === h.highlight_id) setPlaying(null);
  };

  if (demo) {
    return (
      <section className={`${card} p-4`} aria-labelledby="highlights-title">
        <h2 id="highlights-title" className={label}>
          Highlight playlist
        </h2>
        <p className="mt-2 text-caption text-fg-muted">Highlights aren’t available in demo mode.</p>
      </section>
    );
  }

  const activeSrc = playing ? highlightClipSrc(playing) : null;

  return (
    <section className={`${card} mt-6 p-4 sm:p-5`} aria-labelledby="highlights-title" data-highlight-playlist>
      <h2 id="highlights-title" className={label}>
        Highlight playlist
      </h2>
      <p className="mt-1 text-caption text-fg-muted">Trim short clips from the spotlight export. Each clip is a downloadable H.264 MP4.</p>

      <div className="mt-4 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <label className="block text-caption text-fg-muted">
          Start (s)
          <input
            type="number"
            min={0}
            step={0.1}
            value={startT}
            onChange={(e) => setStartT(e.target.value)}
            className={`mt-1 h-10 w-full rounded-lg border border-line-input bg-surface-base px-2 font-mono text-body text-fg ${focusRing}`}
          />
        </label>
        <label className="block text-caption text-fg-muted">
          End (s)
          <input
            type="number"
            min={0}
            step={0.1}
            value={endT}
            onChange={(e) => setEndT(e.target.value)}
            className={`mt-1 h-10 w-full rounded-lg border border-line-input bg-surface-base px-2 font-mono text-body text-fg ${focusRing}`}
          />
        </label>
        <button type="button" className={`${btn.primary} h-10`} onClick={() => save()} disabled={busy}>
          {busy ? 'Saving…' : 'Save clip'}
        </button>
      </div>
      <label className="mt-2 block text-caption text-fg-muted">
        Title (optional)
        <input
          type="text"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={120}
          className={`mt-1 h-10 w-full rounded-lg border border-line-input bg-surface-base px-2 text-body text-fg ${focusRing}`}
        />
      </label>

      {suggestions.length > 0 && (
        <div className="mt-4">
          <p className={label}>Suggested moments</p>
          <ul className="mt-2 flex flex-wrap gap-2">
            {suggestions.map((s) => (
              <li key={`${s.kind}-${s.start_t}-${s.end_t}`}>
                <button
                  type="button"
                  className={`${btn.secondary} h-9`}
                  onClick={() => {
                    setStartT(String(s.start_t));
                    setEndT(String(s.end_t));
                    setTitle(s.label || '');
                    save(s);
                  }}
                  disabled={busy}
                >
                  {s.label || s.kind} · {formatTime(s.start_t, true)}–{formatTime(s.end_t, true)}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {error && (
        <p role="alert" className="mt-3 text-caption text-risk-high">
          {error}
        </p>
      )}

      {activeSrc && (
        <div className="mt-4">
          <video key={activeSrc} src={activeSrc} controls playsInline className="aspect-video w-full rounded-xl bg-slate-950" />
          <a href={activeSrc} download className={`${btn.secondary} mt-2 inline-flex h-9`}>
            Download clip
          </a>
        </div>
      )}

      <ul className="mt-4 divide-y divide-line" data-highlight-list>
        {clips.length === 0 ? (
          <li className="py-2 text-caption text-fg-muted">No saved highlights yet.</li>
        ) : (
          clips.map((h) => (
            <li key={h.highlight_id} className="flex flex-wrap items-center gap-3 py-2.5">
              <button type="button" className={`rounded text-left font-mono text-body text-fg underline-offset-4 hover:underline ${focusRing}`} onClick={() => setPlaying(h)}>
                {h.title || `Clip ${h.highlight_id}`}
              </button>
              <span className="text-caption text-fg-muted">
                {formatTime(h.start_t, true)}–{formatTime(h.end_t, true)} · {h.kind}
              </span>
              {h.clip_url && (
                <a href={highlightClipSrc(h)} download className={`${btn.ghost} h-9 px-2`}>
                  Download
                </a>
              )}
              <button type="button" className={`${btn.ghost} ml-auto h-9 px-2`} onClick={() => remove(h)}>
                Delete
              </button>
            </li>
          ))
        )}
      </ul>
    </section>
  );
}
