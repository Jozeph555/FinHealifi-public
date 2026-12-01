import { useEffect, useRef } from "react";
import api from "../../services/api";
import useAdvisorChat from "../../hooks/useAdvisorChat";
import { markdownBlocks } from "../../utils/home";
import QuickQuestions from "./QuickQuestions";

function Markdown({ text }) {
  return markdownBlocks(text).map((block, i) =>
    block.type === "ol" ? (
      <ol key={i} className="ml-5 list-decimal space-y-1">
        {block.items.map((parts, j) => (
          <li key={j}>
            <Parts parts={parts} />
          </li>
        ))}
      </ol>
    ) : (
      <p key={i}>
        <Parts parts={block.parts} />
      </p>
    )
  );
}

function Parts({ parts }) {
  return parts.map((p, i) => (p.bold ? <strong key={i}>{p.text}</strong> : <span key={i}>{p.text}</span>));
}

// Стрічка радника на головній. Кнопки-питання додають статичну відповідь
// (role "static") без звернення до моделі; вона не надсилається радникові.
// Запитання з поля вводу йдуть у POST /advisor/answer, як на сторінці радника.
// planNote — речення над полем вводу (null — без нього).
export default function AdvisorThread({ quickQuestions, planNote = null }) {
  const { messages, setMessages, suggestions, input, setInput, isSending, error, setError, askQuestion } =
    useAdvisorChat();
  const bottomRef = useRef(null);

  useEffect(() => {
    if (messages.length) bottomRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [messages]);

  async function showQuickAnswer(q) {
    setError(null);
    try {
      const res = await api.get(`/quick-answers/${q.key}`);
      setMessages((prev) => [...prev, { role: "static", label: res.data.label, text: res.data.markdown }]);
    } catch {
      setError("Не вдалося показати відповідь. Спробуй ще раз.");
    }
  }

  function handleSubmit(e) {
    e.preventDefault();
    askQuestion(input);
  }

  return (
    <section aria-label="Радник" className="space-y-3">
      <h2 className="text-sm font-medium uppercase tracking-wide text-ink/50">Запитання</h2>
      <QuickQuestions questions={quickQuestions} onAsk={showQuickAnswer} disabled={isSending} />

      {messages.length === 0 ? (
        <p className="text-sm text-ink/60">Запитай про свої борги або обери питання вище.</p>
      ) : (
        <div className="space-y-4 rounded-xl bg-ink/[0.04] px-4 py-5">
          {messages.map((m, i) => (
            <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div className="max-w-[90%] sm:max-w-[80%]">
                {m.role === "assistant" && <p className="mb-1 text-xs font-medium text-forest/70">Радник</p>}
                {m.role === "static" && <p className="mb-1 text-xs font-medium text-ink/50">Довідка · {m.label}</p>}
                <div
                  className={`space-y-2 rounded-xl px-4 py-2.5 text-sm ${
                    m.role === "user"
                      ? "bg-forest text-paper"
                      : m.role === "static"
                        ? "border border-ink/10 bg-white text-ink"
                        : "border border-forest/15 bg-forest/5 text-ink"
                  }`}
                >
                  {m.role === "static" ? <Markdown text={m.text} /> : m.text}
                </div>
              </div>
            </div>
          ))}
          {isSending && <p className="text-xs text-ink/40">Радник думає...</p>}
          <div ref={bottomRef} />
        </div>
      )}
      {error && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{error}</p>}

      {suggestions.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {suggestions.map((q, i) => (
            <button
              key={i}
              type="button"
              onClick={() => askQuestion(q)}
              disabled={isSending}
              className="rounded-full border border-gold/40 bg-gold/10 px-3 py-1.5 text-xs text-ink transition hover:bg-gold/20 disabled:opacity-50"
            >
              {q}
            </button>
          ))}
        </div>
      )}

      {planNote && <p className="text-sm text-ink/70">{planNote}</p>}

      <form onSubmit={handleSubmit}>
        <label htmlFor="home-advisor-question" className="sr-only">
          Твоє запитання
        </label>
        <div className="flex gap-2">
          <input
            id="home-advisor-question"
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Напр.: Скільки я переплачу відсотків?"
            disabled={isSending}
            className="min-w-0 flex-1 rounded-lg border-2 border-ink/25 bg-white px-3 py-2.5 outline-none placeholder:text-ink/40 focus:border-forest focus:ring-2 focus:ring-forest/30 disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={isSending || !input.trim()}
            className="rounded-lg bg-forest px-4 py-2.5 font-medium text-paper transition hover:bg-forest-light disabled:opacity-50"
          >
            Надіслати
          </button>
        </div>
      </form>
    </section>
  );
}
