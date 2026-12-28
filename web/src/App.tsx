import { useEffect, useState } from "react";
import { DrillsPage } from "./components/DrillsPage";
import { TablePage } from "./components/TablePage";
import { TrainPage } from "./components/TrainPage";

type Page = "table" | "train" | "drills";

function pageFromHash(): Page {
  const h = window.location.hash;
  return h === "#drills" ? "drills" : h === "#train" ? "train" : "table";
}

export function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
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
          <a className={page === "drills" ? "active" : ""} href="#drills">
            Math drills
          </a>
        </nav>
      </header>
      {page === "table" ? <TablePage acceptThreshold={10} /> : page === "train" ? <TrainPage /> : <DrillsPage />}
      <footer className="attribution">
        Preflop ranges:{" "}
        <a href="https://github.com/a-hanamoto/leakproof-preflop-ranges" target="_blank" rel="noreferrer">
          Leakproof 6max-100bb-norake 1.0.0
        </a>
        ,{" "}
        <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
          CC BY 4.0
        </a>
        . Unmodified data; strategies are a computed approximation.
      </footer>
    </div>
  );
}
