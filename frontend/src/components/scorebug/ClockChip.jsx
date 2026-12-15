/** Match clock MM:SS = offset + video time. Centred between score boxes. */
export function formatMatchClock(offsetS, videoTimeS) {
  const total = Math.max(0, Math.floor(Number(offsetS || 0) + Number(videoTimeS || 0)));
  const mm = String(Math.floor(total / 60)).padStart(2, '0');
  const ss = String(total % 60).padStart(2, '0');
  return `${mm}:${ss}`;
}

export default function ClockChip({ offsetS = 0, videoTimeS = 0 }) {
  return (
    <div
      className="rounded-md bg-white/15 px-2.5 py-1 font-sans text-sm font-bold tabular-nums tracking-wider text-white sm:px-3 sm:text-base"
      data-clock-chip
      aria-label="Match clock"
    >
      {formatMatchClock(offsetS, videoTimeS)}
    </div>
  );
}
