/**
 * Semi-transparent floating telemetry pill: large distance/speed numbers,
 * spaced unit labels, optional tiny est. tag. ~1.2x prior size.
 */
export default function TelemetryCard({
  label,
  distanceM = 0,
  speedKmh = null,
  estimated = false,
  x = 0,
  y = 0,
  pinned = false,
}) {
  const dist =
    distanceM < 1000
      ? { num: Number(distanceM).toFixed(1), unit: 'm' }
      : { num: (distanceM / 1000).toFixed(2), unit: 'km' };
  const speedNum = speedKmh == null || Number.isNaN(Number(speedKmh)) ? '--' : Number(speedKmh).toFixed(1);

  return (
    <div
      className="pointer-events-none absolute z-30 min-w-[9rem] rounded-2xl border border-white/20 px-3.5 py-2.5"
      style={{
        left: x,
        top: y,
        background: 'linear-gradient(180deg, rgba(16,20,28,0.86) 0%, rgba(10,14,20,0.82) 100%)',
        boxShadow: pinned
          ? 'inset 0 1px 0 rgba(255,255,255,0.18), 0 0 0 1px rgba(255,255,255,0.08), 0 8px 24px rgba(0,0,0,0.45)'
          : 'inset 0 1px 0 rgba(255,255,255,0.16), 0 8px 24px rgba(0,0,0,0.4)',
        backdropFilter: 'blur(8px)',
        fontFamily: 'Inter, system-ui, sans-serif',
        transform: 'translateZ(0)',
      }}
      data-telemetry-card
      data-pinned={pinned ? 'true' : undefined}
      role="status"
    >
      <div className="text-[11px] font-medium uppercase tracking-wide text-white/60">{label}</div>
      <div className="mt-1.5 flex items-baseline gap-3">
        <span className="text-[1.75rem] font-bold tabular-nums leading-none text-white">{dist.num}</span>
        <span className="text-xs font-medium leading-none text-white/55">{dist.unit}</span>
        {estimated && (
          <span
            className="rounded px-1.5 py-0.5 text-[9px] font-medium uppercase tracking-wide text-white/75"
            style={{ background: 'rgba(40,48,58,0.92)' }}
          >
            est.
          </span>
        )}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-[1.75rem] font-bold tabular-nums leading-none text-white">{speedNum}</span>
        <span className="text-xs font-medium leading-none text-white/55">km/h</span>
      </div>
    </div>
  );
}
