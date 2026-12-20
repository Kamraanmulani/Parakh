/** Three steps filled up to the level. Decorative: the level is written beside it. */
export function LevelMeter({ level }: { level: number | null }) {
  return (
    <span className="meter3" aria-hidden="true">
      {[1, 2, 3].map((step) => (
        <i key={step} className={level !== null && step <= level ? "on" : undefined} />
      ))}
    </span>
  );
}
