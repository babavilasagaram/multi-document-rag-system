const themes = [
  "earth",
  "space",
  "ocean",
  "attention",
  "deep",
  "mountain",
  "machine",
  "poster",
  "vector",
  "orbit",
  "cognitive",
] as const;
const patterns = [
  /earth|planet|climate/i,
  /architecture|\bform\b|space/i,
  /ocean|\bsea\b|water/i,
  /attention|transformer/i,
  /deep|human|mind/i,
  /mountain|nature/i,
  /machine|learning/i,
  /grid|design/i,
  /vector|data/i,
  /astronom|solar/i,
  /cognitive|system/i,
];

export const cleanTitle = (name: string) =>
  name
    .replace(/\.pdf$/i, "")
    .replace(/[_-]+/g, " ")
    .trim() || name;

export function Cover({ name, compact = false }: { name: string; compact?: boolean }) {
  const match = patterns.findIndex((p) => p.test(name));
  const style =
    themes[
      match < 0
        ? Array.from(name).reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0) % themes.length
        : match
    ];
  const title = cleanTitle(name);
  return (
    <span
      aria-hidden="true"
      className={
        "cover " +
        style +
        (/modern architecture/i.test(name) ? " mono" : "") +
        (compact ? " miniature" : "")
      }
    >
      <span className="cover-art" />
      {(style === "vector" || style === "cognitive") && (
        <svg
          className="dots"
          viewBox="0 0 220 160"
          fill="none"
          stroke="currentColor"
          strokeDasharray=".2 4"
          strokeWidth="2"
          strokeLinecap="round"
        >
          {Array.from({ length: 38 }, (_, i) => (
            <path
              key={i}
              d={`M0 ${80 + i * 3} Q50 ${-30 + i * 7} 115 ${90 + i * 1.4} T250 ${i * 4}`}
            />
          ))}
        </svg>
      )}
      {style === "orbit" && (
        <svg
          className="orbits"
          viewBox="0 0 200 200"
          stroke="#c8ad75"
          strokeWidth=".65"
          fill="none"
        >
          {Array.from({ length: 7 }, (_, i) => (
            <ellipse key={i} cx="136" cy="130" rx={35 + 20 * i} ry={30 + 15 * i} />
          ))}
          <circle cx="136" cy="130" r="21" fill="#e1bd77" />
          <circle cx="61" cy="130" r="4" fill="#ddd" />
        </svg>
      )}
      {style === "poster" && (
        <svg className="spiral" viewBox="0 0 200 125" fill="none" stroke="currentColor">
          <path d="M1 1H199V124H1ZM124 1V124M124 77H199M153 77V124M124 95H153M135 95V77" />
          <path d="M1 124A123 123 0 0 1 124 1A75 75 0 0 1 199 76A47 47 0 0 1 152 123A28 28 0 0 1 124 95A18 18 0 0 1 142 77A11 11 0 0 1 153 88" />
        </svg>
      )}
      {style === "machine" && (
        <svg
          className="stripes"
          viewBox="0 0 220 190"
          fill="none"
          stroke="currentColor"
          strokeWidth="5"
        >
          {Array.from({ length: 16 }, (_, i) => (
            <path
              key={i}
              transform={"translate(" + i * 10 + " " + i * 10 + ")"}
              d="M-160 65H15Q60 65 60 20V0Q60 -40 100 -40H230"
            />
          ))}
        </svg>
      )}
      <span className={"cover-title " + (title.length > 19 ? "long" : "")}>
        {title.length < 19 ? title.replace(" ", "\n") : title}
      </span>
    </span>
  );
}
export function CoverFan() {
  return (
    <div className="fan" aria-hidden="true">
      {["Form & Space", "Machine Learning", "Earth Systems", "Grid Systems", "Ocean Atlas"].map(
        (n) => (
          <Cover name={n} key={n} />
        ),
      )}
    </div>
  );
}
