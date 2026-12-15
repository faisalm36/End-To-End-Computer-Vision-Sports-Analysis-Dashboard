/** Single-team score in its own box (never concatenated with the other score). */
export default function ScoreBox({ score }) {
  const n = Number.isFinite(Number(score)) ? Math.max(0, Math.trunc(Number(score))) : 0;
  return (
    <div
      className="flex min-w-[1.75rem] items-center justify-center rounded-md bg-black/45 px-2 py-1 font-sans text-sm font-bold tabular-nums text-white sm:min-w-[2rem] sm:text-base"
      data-score-box
    >
      {n}
    </div>
  );
}
