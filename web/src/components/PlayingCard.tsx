// Four-color deck: spades black, hearts red, diamonds blue, clubs green.
const SUIT: Record<string, { symbol: string; cls: string; name: string }> = {
  s: { symbol: "♠", cls: "suit-s", name: "spades" },
  h: { symbol: "♥", cls: "suit-h", name: "hearts" },
  d: { symbol: "♦", cls: "suit-d", name: "diamonds" },
  c: { symbol: "♣", cls: "suit-c", name: "clubs" },
};

export function PlayingCard({ card }: { card: string }) {
  const rank = card[0] === "T" ? "10" : card[0];
  const suit = SUIT[card[1]];
  return (
    <span className={`card ${suit.cls}`} aria-label={`${rank} of ${suit.name}`}>
      <span className="card-rank">{rank}</span>
      <span className="card-suit">{suit.symbol}</span>
    </span>
  );
}

export function CardRow({ label, cards }: { label: string; cards: string[] }) {
  if (cards.length === 0) return null;
  return (
    <div className="card-row">
      <span className="card-row-label">{label}</span>
      <span className="card-row-cards">
        {cards.map((c) => (
          <PlayingCard key={c} card={c} />
        ))}
      </span>
    </div>
  );
}
