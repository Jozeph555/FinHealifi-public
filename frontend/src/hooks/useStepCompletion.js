import { createContext, useContext } from "react";

// Контекст сторінки функціоналу (надає PageShell): чи сторінку відкрито з
// головної, complete() — після успішної дії оновити дані головної й показати
// банер наступного кроку, skip(stepKey, status) — зберегти рішення щодо
// кроку (POST /steps) і так само показати банер; hideBanner() — сховати банер
// (наприклад, при перемиканні вкладки), не змінюючи решти стану сторінки.
export const StepCompletionContext = createContext({
  fromHome: false,
  step: null,
  complete: async () => null,
  skip: async () => null,
  hideBanner: () => {},
});

export default function useStepCompletion() {
  return useContext(StepCompletionContext);
}
