import { useEffect, useRef, useState } from 'react';
import { useContentRect, useVideoFrame } from '../track/hooks';
import MatchInfoForm from './MatchInfoForm';
import PlayerHoverLayer from './PlayerHoverLayer';
import ScoreBar from './ScoreBar';

/**
 * Interactive scorebug on the *source* video (not the burned-in MP4).
 *
 * The export MP4 still gets the PIL score bar + pinned telemetry card; this
 * view layers a live ScoreBar + hover/click TelemetryCard in React so hit
 * testing works. Overlay geometry is object-fit aware via useContentRect.
 */
export default function InteractiveScorebug({
  sourceUrl,
  telemetry,
  matchInfo,
  onSaveMatchInfo,
  scorebugMeta,
  burnedInUrl,
}) {
  const wrapRef = useRef(null);
  const videoRef = useRef(null);
  const [videoTime, setVideoTime] = useState(0);
  const [saving, setSaving] = useState(false);

  const fps = telemetry?.fps || scorebugMeta?.fps || 30;
  const mediaW = telemetry?.width || scorebugMeta?.width || 1280;
  const mediaH = telemetry?.height || scorebugMeta?.height || 720;
  const frameCount = telemetry
    ? Math.max(0, ...Object.values(telemetry.tracks || {}).flatMap((rows) => rows.map((r) => r[0]))) + 1
    : Math.round((scorebugMeta?.total_frames || 0));

  const contentRect = useContentRect(wrapRef, mediaW, mediaH);
  const [frame] = useVideoFrame(videoRef, fps, frameCount || Infinity, [sourceUrl]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return undefined;
    const sync = () => setVideoTime(v.currentTime || 0);
    v.addEventListener('timeupdate', sync);
    v.addEventListener('seeked', sync);
    return () => {
      v.removeEventListener('timeupdate', sync);
      v.removeEventListener('seeked', sync);
    };
  }, [sourceUrl]);

  const save = async (next) => {
    setSaving(true);
    try {
      await onSaveMatchInfo(next);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div data-interactive-scorebug>
      <p className="text-caption text-fg-muted">
        Interactive overlay on the clean source video (hover a player for distance/speed; click to pin, Esc or click again to close).
        A burned-in export with the same broadcast bar is available below for download/playback.
      </p>

      <div ref={wrapRef} className="relative mt-3 overflow-hidden rounded-lg bg-black" style={{ maxHeight: 600 }}>
        <video
          ref={videoRef}
          controls
          className="block h-full max-h-[600px] w-full object-contain"
          src={sourceUrl}
          crossOrigin="anonymous"
        >
          Your browser does not support the video tag.
        </video>

        <ScoreBar matchInfo={matchInfo} videoTimeS={videoTime} />

        {telemetry && (
          <PlayerHoverLayer
            telemetry={telemetry}
            frame={frame}
            contentRect={contentRect}
            estimated={Boolean(telemetry.estimated ?? scorebugMeta?.estimated)}
            targetTrackId={telemetry.target_track_id ?? scorebugMeta?.target_track_id}
          />
        )}
      </div>

      {!telemetry && (
        <p className="mt-2 text-caption text-fg-muted">
          Telemetry is not available yet — regenerate the scorebug to enable player hover cards.
        </p>
      )}

      <MatchInfoForm value={matchInfo} onSave={save} saving={saving} />

      {burnedInUrl && (
        <details className="mt-4">
          <summary className="cursor-pointer text-sm text-fg-secondary hover:text-fg">Burned-in export (MP4)</summary>
          <video controls className="mt-2 w-full rounded-lg" src={burnedInUrl} style={{ maxHeight: 360 }}>
            Your browser does not support the video tag.
          </video>
        </details>
      )}
    </div>
  );
}
