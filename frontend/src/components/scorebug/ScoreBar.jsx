import ClockChip from './ClockChip';
import ScoreBox from './ScoreBox';
import TeamChip from './TeamChip';

/**
 * Streamlined single-row broadcast bar hugging the bottom of the video.
 * Match chrome only — no player telemetry.
 */
export default function ScoreBar({ matchInfo, videoTimeS = 0, style }) {
  const info = matchInfo || {};
  const period = info.period || '1H';

  return (
    <div
      className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex justify-center px-2 pb-2 sm:px-3 sm:pb-3"
      style={style}
      data-score-bar
    >
      <div
        className="flex w-full max-w-3xl items-center justify-center gap-1.5 rounded-xl border border-white/15 px-2 py-1.5 shadow-[0_4px_16px_rgba(0,0,0,0.35)] sm:gap-2 sm:px-3"
        style={{
          background: 'linear-gradient(180deg, rgba(30,36,46,0.72) 0%, rgba(12,16,22,0.78) 100%)',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.12), 0 4px 16px rgba(0,0,0,0.35)',
          backdropFilter: 'blur(6px)',
        }}
      >
        <TeamChip shortName={info.home_short} color={info.home_color} />
        <ScoreBox score={info.home_score} />
        <ClockChip offsetS={info.clock_offset_s} videoTimeS={videoTimeS} />
        <ScoreBox score={info.away_score} />
        <TeamChip shortName={info.away_short} color={info.away_color} align="right" />
        <div className="ml-1 rounded-md bg-white/10 px-2 py-1 font-sans text-[10px] font-medium tracking-wide text-white/80 sm:text-[11px]">
          {period}
        </div>
      </div>
    </div>
  );
}
