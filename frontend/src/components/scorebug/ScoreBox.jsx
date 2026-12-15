import { CHIP_SURFACE } from './chipStyles';

/** Single-team score in its own dark chip (same height as team chips). */
export default function ScoreBox({ score }) {
  const n = Number.isFinite(Number(score)) ? Math.max(0, Math.trunc(Number(score))) : 0;
  return (
    <div
      className="flex h-8 min-w-[2rem] items-center justify-center rounded-md px-2.5 font-sans text-sm font-bold tabular-nums text-white sm:h-9 sm:min-w-[2.25rem] sm:text-base"
      style={CHIP_SURFACE}
      data-score-box
    >
      {n}
    </div>
  );
}
