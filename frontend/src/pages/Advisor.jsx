import { useState, useEffect, useRef } from "react";
import api from "../services/api";
import useAdvisorChat from "../hooks/useAdvisorChat";

export default function Advisor() {
  const { messages, suggestions, setSuggestions, input, setInput, isSending, error, setError, askQuestion } =
    useAdvisorChat();
  const [isLoadingInitial, setIsLoadingInitial] = useState(true);
  const bottomRef = useRef(null);

  useEffect(() => {
    api
      .get("/advisor/questions")
      .then((res) => setSuggestions(res.data.questions))
      .catch(() => setError("Не вдалося завантажити початкові запитання."))
      .finally(() => setIsLoadingInitial(false));
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function handleSubmit(e) {
    e.preventDefault();
    askQuestion(input);
  }

  return (
    <div className="flex h-[calc(100vh-8rem)] flex-col">
      <h1 className="mb-4 font-display text-2xl font-semibold text-forest">Радник</h1>

      {/* Історія розмови: тло сторінки без рамки, щоб не нагадувати поле вводу */}
      <div className="flex-1 cursor-default space-y-4 overflow-y-auto rounded-xl bg-ink/[0.04] px-5 py-6">
        {isLoadingInitial ? (
          <p className="text-sm text-ink/50">Готуємо запитання на основі твоїх даних...</p>
        ) : messages.length === 0 ? (
          <p className="text-sm text-ink/60">
            Тут з'являться відповіді радника. Напиши запитання в полі внизу або обери одне з підказаних.
          </p>
        ) : (
          messages.map((m, i) => (
            <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div className="max-w-[80%]">
                {m.role === "assistant" && <p className="mb-1 text-xs font-medium text-forest/70">Радник</p>}
                <div
                  className={`rounded-xl px-4 py-2.5 text-sm ${
                    m.role === "user" ? "bg-forest text-paper" : "border border-forest/15 bg-forest/5 text-ink"
                  }`}
                >
                  {m.text}
                </div>
              </div>
            </div>
          ))
        )}
        {isSending && <p className="text-xs text-ink/40">Радник думає...</p>}
        {error && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{error}</p>}
        <div ref={bottomRef} />
      </div>

      {/* Поле вводу: окрема біла панель з видимою рамкою */}
      <div className="mt-4 rounded-xl border-2 border-ink/20 bg-white p-4 shadow-sm">
        {suggestions.length > 0 && (
          <div className="mb-3">
            <p className="mb-1.5 text-xs text-ink/50">Можна запитати:</p>
            <div className="flex flex-wrap gap-2">
              {suggestions.map((q, i) => (
                <button
                  key={i}
                  onClick={() => askQuestion(q)}
                  disabled={isSending}
                  className="rounded-full border border-gold/40 bg-gold/10 px-3 py-1.5 text-xs text-ink transition hover:bg-gold/20 disabled:opacity-50"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <label htmlFor="advisor-question" className="mb-1.5 block text-sm font-medium text-ink">
            Твоє запитання
          </label>
          <div className="flex gap-2">
            <input
              id="advisor-question"
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Напр.: Скільки я переплачу відсотків?"
              disabled={isSending}
              className="flex-1 rounded-lg border-2 border-ink/25 bg-white px-3 py-2.5 outline-none placeholder:text-ink/40 focus:border-forest focus:ring-2 focus:ring-forest/30 disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={isSending || !input.trim()}
              className="rounded-lg bg-forest px-5 py-2.5 font-medium text-paper transition hover:bg-forest-light disabled:opacity-50"
            >
              Надіслати
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
