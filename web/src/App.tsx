import { DrillsPage } from "./components/DrillsPage";

// Only the drills page exists so far; the table (Stage 2) and review pages come later.
export function App() {
  return (
    <div className="app">
      <header className="topbar">
        <span className="logo">GTO Trainer</span>
        <nav>
          <a className="active" href="#drills">
            Drills
          </a>
        </nav>
      </header>
      <DrillsPage />
    </div>
  );
}
