import { CHIP_SURFACE } from './chipStyles';

/** Team wordmark chip: colour swatch + short name (max 4). */
export default function TeamChip({ shortName, color, align = 'left' }) {
  const name = String(shortName || '').slice(0, 4).toUpperCase() || 'TEAM';
  return (
    <div
      className={`flex h-8 items-center gap-1.5 rounded-md px-2.5 sm:h-9 sm:px-3 ${align === 'right' ? 'flex-row-reverse' : ''}`}
      style={CHIP_SURFACE}
      data-team-chip
    >
      <span
        className="inline-block h-3 w-3 shrink-0 rounded-sm ring-1 ring-white/30 sm:h-3.5 sm:w-3.5"
        style={{ backgroundColor: color || '#64748b' }}
        aria-hidden
      />
      <span className="font-sans text-xs font-semibold tracking-wide text-white sm:text-sm">{name}</span>
    </div>
  );
}
