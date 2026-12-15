import { CHIP_SURFACE, CHIP_SURFACE_CLOCK } from './chipStyles';

/** Match clock MM:SS = offset + video time. Period sits directly above. */
export function formatMatchClock(offsetS, videoTimeS) {
  const total = Math.max(0, Math.floor(Number(offsetS || 0) + Number(videoTimeS || 0)));
  const mm = String(Math.floor(total / 60)).padStart(2, '0');
  const ss = String(total % 60).padStart(2, '0');
  return `${mm}:${ss}`;
}

export default function ClockChip({ offsetS = 0, videoTimeS = 0, period = '1H' }) {
  return (
    <div className="flex flex-col items-center gap-0.5" data-clock-stack>
      <div
        className="rounded px-2 py-0.5 font-sans text-[10px] font-semibold tracking-wide text-white/90 sm:text-[11px]"
        style={CHIP_SURFACE}
        data-period-chip
      >
        {period || '1H'}
      </div>
      <div
        className="rounded-md px-3 py-1.5 font-sans text-base font-bold tabular-nums tracking-wider text-white sm:px-3.5 sm:text-lg"
        style={CHIP_SURFACE_CLOCK}
        data-clock-chip
        aria-label="Match clock"
      >
        {formatMatchClock(offsetS, videoTimeS)}
      </div>
    </div>
  );
}
