import { useEffect, useState } from "react";
import { DrillsPage } from "./components/DrillsPage";
import { TablePage } from "./components/TablePage";

type Page = "table" | "drills";

function pageFromHash(): Page {
  return window.location.hash === "#drills" ? "drills" : "table";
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
          <a className={page === "drills" ? "active" : ""} href="#drills">
            Drills
          </a>
        </nav>
      </header>
      {page === "table" ? <TablePage acceptThreshold={10} /> : <DrillsPage />}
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
