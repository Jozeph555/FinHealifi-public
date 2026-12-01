// Кнопки-питання: відповідь з'являється в стрічці нижче, без переходу на іншу сторінку.
export default function QuickQuestions({ questions, onAsk, disabled }) {
  if (!questions?.length) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {questions.map((q) => (
        <button
          key={q.key}
          type="button"
          disabled={disabled}
          onClick={() => onAsk(q)}
          className="rounded-full border border-gold/40 bg-gold/10 px-3 py-1.5 text-xs text-ink transition hover:bg-gold/20 disabled:opacity-50"
        >
          {q.label}
        </button>
      ))}
    </div>
  );
}
