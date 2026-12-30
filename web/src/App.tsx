import { useEffect, useState } from "react";
import { DrillsPage } from "./components/DrillsPage";
import { TablePage } from "./components/TablePage";
import { ReviewPage } from "./components/ReviewPage";
import { TrainPage } from "./components/TrainPage";

type Page = "table" | "train" | "review" | "drills";

function pageFromHash(): Page {
  const h = window.location.hash.split("?")[0];
  return h === "#drills" ? "drills" : h === "#train" ? "train" : h === "#review" ? "review" : "table";
}

export function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onHash = () => {
      setPage(pageFromHash());
      setHash(window.location.hash);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <span className="logo">GTO Trainer</span>
        <nav>
          <a className={page === "table" ? "active" : ""} href="#table">
            Table
          </a>
          <a className={page === "train" ? "active" : ""} href="#train">
            Train
          </a>
          <a className={page === "review" ? "active" : ""} href="#review">
            Review
          </a>
          <a className={page === "drills" ? "active" : ""} href="#drills">
            Math drills
          </a>
        </nav>
      </header>
      {page === "table" ? (
        <TablePage acceptThreshold={10} />
      ) : page === "train" ? (
        <TrainPage key={hash} />
      ) : page === "review" ? (
        <ReviewPage />
      ) : (
        <DrillsPage />
      )}
      <footer className="attribution">
        Preflop ranges:{" "}
        <a href="https://github.com/a-hanamoto/leakproof-preflop-ranges" target="_blank" rel="noreferrer">
          Leakproof 6max-100bb-norake 1.0.0
        </a>
        ,{" "}
        <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
          CC BY 4.0
        </a>
        , unmodified (its strategies are a computed approximation). Spots it leaves out (squeezes, cold
        4-bets, replies to shoves) are computed by this trainer (approximate).
      </footer>
    </div>
  );
}
