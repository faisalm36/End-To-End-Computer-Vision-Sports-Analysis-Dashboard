import { useEffect, useMemo, useState } from 'react';
import TelemetryCard from './TelemetryCard';

const CARD_W = 168; // ~1.2x+ for spaced units / est. tag
const CARD_H = 112;

/** Build frame → players index from compact telemetry JSON. */
export function indexTelemetry(telemetry) {
  const byFrame = new Map();
  if (!telemetry?.tracks) return byFrame;
  for (const [tid, rows] of Object.entries(telemetry.tracks)) {
    const trackId = Number(tid);
    for (const row of rows || []) {
      const [frame, x1, y1, x2, y2, dist, speed] = row;
      const f = Math.trunc(frame);
      if (!byFrame.has(f)) byFrame.set(f, []);
      byFrame.get(f).push({
        trackId,
        x1,
        y1,
        x2,
        y2,
        distanceM: dist,
        speedKmh: speed,
      });
    }
  }
  return byFrame;
}

function clampCard(x, y, boundW, boundH) {
  const left = Math.max(4, Math.min(x, boundW - CARD_W - 4));
  const top = Math.max(4, Math.min(y, boundH - CARD_H - 4));
  return { left, top };
}

/**
 * Hit-tests mouse against current-frame player boxes (video pixel space mapped
 * through the object-fit content rect). Hover shows a card; click pins; Esc /
 * second click closes.
 */
export default function PlayerHoverLayer({
  telemetry,
  frame = 0,
  contentRect,
  estimated = false,
  targetTrackId = null,
}) {
  const byFrame = useMemo(() => indexTelemetry(telemetry), [telemetry]);
  const players = byFrame.get(Math.trunc(frame)) || [];

  const [hoverId, setHoverId] = useState(null);
  const [pinnedId, setPinnedId] = useState(null);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        setPinnedId(null);
        setHoverId(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  if (!contentRect?.w || !telemetry?.width) return null;

  const sx = contentRect.w / telemetry.width;
  const sy = contentRect.h / telemetry.height;

  const activeId = pinnedId ?? hoverId;
  const active = activeId != null ? players.find((p) => p.trackId === activeId) : null;

  let cardPos = null;
  if (active) {
    const cx = contentRect.x + ((active.x1 + active.x2) / 2) * sx;
    const top = contentRect.y + active.y1 * sy - CARD_H - 8;
    cardPos = clampCard(cx - CARD_W / 2, top, contentRect.cw, contentRect.ch);
  }

  const hitTest = (clientX, clientY, el) => {
    const bounds = el.getBoundingClientRect();
    const mx = clientX - bounds.left;
    const my = clientY - bounds.top;
    // Convert to video pixel space
    const vx = (mx - contentRect.x) / sx;
    const vy = (my - contentRect.y) / sy;
    let hit = null;
    let bestArea = Infinity;
    for (const p of players) {
      if (vx >= p.x1 && vx <= p.x2 && vy >= p.y1 && vy <= p.y2) {
        const area = (p.x2 - p.x1) * (p.y2 - p.y1);
        if (area < bestArea) {
          bestArea = area;
          hit = p;
        }
      }
    }
    return hit;
  };

  return (
    <div
      className="absolute inset-0 z-10"
      data-player-hover-layer
      onMouseMove={(e) => {
        if (pinnedId != null) return;
        const hit = hitTest(e.clientX, e.clientY, e.currentTarget);
        setHoverId(hit ? hit.trackId : null);
      }}
      onMouseLeave={() => {
        if (pinnedId == null) setHoverId(null);
      }}
      onClick={(e) => {
        const hit = hitTest(e.clientX, e.clientY, e.currentTarget);
        if (pinnedId != null) {
          // Second click on same player (or empty) unpins
          if (!hit || hit.trackId === pinnedId) {
            setPinnedId(null);
            setHoverId(hit ? hit.trackId : null);
          } else {
            setPinnedId(hit.trackId);
          }
          return;
        }
        if (hit) {
          setPinnedId(hit.trackId);
          setHoverId(hit.trackId);
        }
      }}
      style={{ cursor: hoverId || pinnedId ? 'pointer' : 'default' }}
    >
      {/* Subtle outline on hovered / pinned / target boxes */}
      <svg className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden>
        {players.map((p) => {
          const activeBox = p.trackId === activeId;
          const isTarget = targetTrackId != null && p.trackId === targetTrackId;
          if (!activeBox && !isTarget) return null;
          const x = contentRect.x + p.x1 * sx;
          const y = contentRect.y + p.y1 * sy;
          const w = (p.x2 - p.x1) * sx;
          const h = (p.y2 - p.y1) * sy;
          return (
            <rect
              key={p.trackId}
              x={x}
              y={y}
              width={w}
              height={h}
              fill="none"
              stroke={activeBox ? 'rgba(255,255,255,0.85)' : 'rgba(255,220,50,0.55)'}
              strokeWidth={activeBox ? 2 : 1.5}
              rx={2}
            />
          );
        })}
      </svg>

      {active && cardPos && (
        <TelemetryCard
          label={`Player ${active.trackId}`}
          distanceM={active.distanceM}
          speedKmh={active.speedKmh}
          estimated={estimated}
          x={cardPos.left}
          y={cardPos.top}
          pinned={pinnedId === active.trackId}
        />
      )}
    </div>
  );
}
