import ClockChip from './ClockChip';
import ScoreBox from './ScoreBox';
import TeamChip from './TeamChip';
import { BAR_SURFACE } from './chipStyles';

function shortOf(info, shortKey, nameKey, fallback) {
  const raw = info?.[shortKey] ?? info?.[nameKey] ?? fallback;
  return String(raw || fallback).slice(0, 4).toUpperCase();
}

/**
 * Streamlined single-row broadcast bar hugging the bottom of the video.
 * Outer shell stays lightly transparent; chips use solid-ish dark bases.
 */
export default function ScoreBar({ matchInfo, videoTimeS = 0, style }) {
  const info = matchInfo || {};
  const period = info.period || '1H';
  const home = shortOf(info, 'home_short', 'home_name', 'HOME');
  const away = shortOf(info, 'away_short', 'away_name', 'AWAY');

  return (
    <div
      className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex justify-center px-2 pb-2 sm:px-3 sm:pb-3"
      style={style}
      data-score-bar
    >
      <div
        className="flex w-full max-w-3xl items-center justify-center gap-1.5 rounded-xl border border-white/15 px-2.5 py-2 sm:gap-2 sm:px-3 sm:py-2.5"
        style={BAR_SURFACE}
      >
        <TeamChip shortName={home} color={info.home_color} />
        <ScoreBox score={info.home_score} />
        <ClockChip offsetS={info.clock_offset_s} videoTimeS={videoTimeS} period={period} />
        <ScoreBox score={info.away_score} />
        <TeamChip shortName={away} color={info.away_color} align="right" />
      </div>
    </div>
  );
}
