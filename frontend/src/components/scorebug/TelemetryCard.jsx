/**
 * Semi-transparent floating telemetry pill: large distance/speed numbers,
 * minimal labels, player name. Position is CSS left/top in overlay pixels.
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
      ? { num: Number(distanceM).toFixed(1), unit: estimated ? 'm est.' : 'm' }
      : { num: (distanceM / 1000).toFixed(2), unit: estimated ? 'km est.' : 'km' };
  const speedNum = speedKmh == null || Number.isNaN(Number(speedKmh)) ? '--' : Number(speedKmh).toFixed(1);

  return (
    <div
      className="pointer-events-none absolute z-30 min-w-[7.5rem] rounded-2xl border border-white/20 px-3 py-2 shadow-[0_6px_20px_rgba(0,0,0,0.4)]"
      style={{
        left: x,
        top: y,
        background: 'linear-gradient(180deg, rgba(16,20,28,0.78) 0%, rgba(10,14,20,0.82) 100%)',
        boxShadow: pinned
          ? 'inset 0 1px 0 rgba(255,255,255,0.14), 0 0 0 1px rgba(255,255,255,0.08), 0 6px 20px rgba(0,0,0,0.45)'
          : 'inset 0 1px 0 rgba(255,255,255,0.12), 0 6px 20px rgba(0,0,0,0.4)',
        backdropFilter: 'blur(8px)',
        fontFamily: 'Inter, system-ui, sans-serif',
        transform: 'translateZ(0)',
      }}
      data-telemetry-card
      data-pinned={pinned ? 'true' : undefined}
      role="status"
    >
      <div className="text-[10px] font-medium uppercase tracking-wide text-white/60">{label}</div>
      <div className="mt-0.5 flex items-baseline gap-1">
        <span className="text-2xl font-bold tabular-nums leading-none text-white">{dist.num}</span>
        <span className="text-[11px] text-white/55">{dist.unit}</span>
      </div>
      <div className="mt-1 flex items-baseline gap-1">
        <span className="text-2xl font-bold tabular-nums leading-none text-white">{speedNum}</span>
        <span className="text-[11px] text-white/55">km/h</span>
      </div>
    </div>
  );
}
