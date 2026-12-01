import { useState } from "react";
import useStepCompletion from "../hooks/useStepCompletion";

// Кнопка рішення щодо кроку (POST /steps/{stepKey}) на сторінці, відкритій з головної;
// після збереження PageShell показує банер наступного кроку. savedText — напис замість
// кнопки після збереження; null — кнопка просто зникає.
export default function StepSkip({ stepKey, status = "skipped", label, savedText = "Збережено." }) {
  const { fromHome, skip } = useStepCompletion();
  const [state, setState] = useState("idle"); // idle | saving | done | error
  if (!fromHome) return null;
  async function handle() {
    setState("saving");
    try {
      await skip(stepKey, status);
      setState("done");
    } catch {
      setState("error");
    }
  }
  if (state === "done") return savedText ? <p className="text-sm text-ink/50">{savedText}</p> : null;
  return (
    <span className="inline-flex items-center gap-2">
      <button
        type="button"
        onClick={handle}
        disabled={state === "saving"}
        className="rounded-lg border border-ink/15 px-3 py-1.5 text-sm text-ink/70 transition hover:border-forest hover:text-ink disabled:opacity-50"
      >
        {label}
      </button>
      {state === "error" && <span className="text-sm text-brick">Не вдалося зберегти.</span>}
    </span>
  );
}
