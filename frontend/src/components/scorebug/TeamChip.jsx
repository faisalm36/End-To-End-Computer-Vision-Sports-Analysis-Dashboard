/** Team wordmark chip: colour swatch + short name (max 4). */
export default function TeamChip({ shortName, color, align = 'left' }) {
  const name = String(shortName || '').slice(0, 4).toUpperCase() || 'TEAM';
  return (
    <div
      className={`flex items-center gap-1.5 rounded-md bg-white/10 px-2 py-1 ${align === 'right' ? 'flex-row-reverse' : ''}`}
      data-team-chip
    >
      <span
        className="inline-block h-2.5 w-2.5 shrink-0 rounded-sm ring-1 ring-white/30"
        style={{ backgroundColor: color || '#64748b' }}
        aria-hidden
      />
      <span className="font-sans text-[11px] font-semibold tracking-wide text-white/95 sm:text-xs">
        {name}
      </span>
    </div>
  );
}
