import { useState } from "react";
import { handsApi, type Grade } from "../api";
import { GradeCard } from "./GradeCard";
import { PostflopGradeCard } from "./PostflopGradeCard";

/** A graded decision plus a flag toggle (flagged spots are kept for replay drills). */
export function DecisionCard({ handId, grade }: { handId: number; grade: Grade }) {
  const [flagged, setFlagged] = useState(!!grade.flagged);
  const idx = grade.idx;
  return (
    <div className="decision">
      {grade.kind === "postflop" ? <PostflopGradeCard grade={grade} /> : <GradeCard grade={grade} />}
      {idx !== undefined && (
        <button
          className={`flag ${flagged ? "on" : ""}`}
          aria-pressed={flagged}
          onClick={() => {
            const next = !flagged;
            setFlagged(next);
            handsApi.flag(handId, idx, next).catch(() => setFlagged(!next));
          }}
          title="Flag this decision to replay it later as a drill"
        >
          {flagged ? "⚑ Flagged" : "⚐ Flag"}
        </button>
      )}
    </div>
  );
}
