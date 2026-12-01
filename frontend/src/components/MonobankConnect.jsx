import { useState, useEffect, useRef } from "react";
import api from "../services/api";
import { clampInteger, normalizeIntegerInput } from "../utils/numberInput";
import { initialMonoSelection, monoAccountLabel, monoAccountOption, monoAccountsById } from "../utils/monobank";

// Глибина історії, місяців: ті самі межі, що в API (SyncStartRequest.months).
const MONTHS_MIN = 1;
const MONTHS_MAX = 24;
const MONTHS_DEFAULT = 1;

export default function MonobankConnect({ onDone }) {
  const [step, setStep] = useState("token"); // token | accounts | syncing | done
  const [token, setToken] = useState("");
  const [error, setError] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const [accounts, setAccounts] = useState([]);
  const [selectedAccounts, setSelectedAccounts] = useState([]);
  // Тип, валюта й останні 4 цифри картки за id рахунку (для підпису).
  const [accountInfo, setAccountInfo] = useState({});
  // Рядок, щоб поле можна було очистити під час набору; число — clampInteger.
  const [months, setMonths] = useState(String(MONTHS_DEFAULT));

  const [jobId, setJobId] = useState(null);
  const [status, setStatus] = useState(null);
  const pollRef = useRef(null);

  async function handleConnect(e) {
    e.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      const res = await api.post("/mono/connect", { token });
      const byId = monoAccountsById(res.data.accounts);
      setAccounts(res.data.account_ids);
      setAccountInfo(byId);
      // За замовчуванням обрані гривневі рахунки, крім ФОП; не-гривневі недоступні.
      setSelectedAccounts(initialMonoSelection(res.data.account_ids, byId));
      setStep("accounts");
    } catch (err) {
      setError(err.response?.data?.detail || "Не вдалося підключити токен.");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleStartSync() {
    setError(null);
    setIsSubmitting(true);
    try {
      const res = await api.post("/mono/sync/start", {
        account_ids: selectedAccounts,
        months: clampInteger(months, MONTHS_MIN, MONTHS_MAX, MONTHS_DEFAULT),
      });
      setJobId(res.data.job_id);
      setStep("syncing");
    } catch (err) {
      setError(err.response?.data?.detail || "Не вдалося запустити синхронізацію.");
    } finally {
      setIsSubmitting(false);
    }
  }

  useEffect(() => {
    if (step !== "syncing" || !jobId) return;

    async function poll() {
      try {
        const res = await api.get(`/mono/sync/status/${jobId}`);
        setStatus(res.data);
        if (res.data.status === "completed") {
          setStep("done");
          clearInterval(pollRef.current);
        } else if (res.data.status === "failed") {
          setError(res.data.error_message || "Синхронізація не вдалась.");
          clearInterval(pollRef.current);
        }
      } catch {
        // мережева похибка одного опитування — не зупиняємо, спробуємо ще раз
      }
    }

    poll();
    pollRef.current = setInterval(poll, 4000);
    return () => clearInterval(pollRef.current);
  }, [step, jobId]);

  function toggleAccount(id) {
    setSelectedAccounts((prev) =>
      prev.includes(id) ? prev.filter((a) => a !== id) : [...prev, id]
    );
  }

  return (
    <div className="space-y-4">
      {step === "token" && (
        <form onSubmit={handleConnect} className="space-y-4">
          <div>
            <label className="mb-1 block text-sm font-medium text-ink">
              Персональний токен Monobank
            </label>
            <input
              type="text"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              className="w-full rounded-lg border border-ink/15 bg-white px-3 py-2.5 font-mono text-sm outline-none focus:border-forest focus:ring-1 focus:ring-forest"
              placeholder="Отримай на api.monobank.ua"
            />
            <p className="mt-1 text-xs text-ink/50">
              Токен зберігається зашифрованим і використовується тільки для читання виписки
            </p>
          </div>
          {error && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{error}</p>}
          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full rounded-lg bg-forest px-4 py-2.5 font-medium text-paper transition hover:bg-forest-light disabled:opacity-50"
          >
            {isSubmitting ? "Перевіряємо..." : "Підключити"}
          </button>
        </form>
      )}

      {step === "accounts" && (
        <div className="space-y-4">
          <p className="text-sm text-ink/70">Обери рахунки для синхронізації:</p>
          <div className="space-y-2">
            {accounts.map((id) => {
              const option = monoAccountOption(accountInfo[id]);
              return (
                <label
                  key={id}
                  className={`flex items-start gap-2 rounded-lg border border-ink/10 px-3 py-2 ${
                    option.supported ? "" : "cursor-not-allowed bg-ink/5"
                  }`}
                >
                  <input
                    type="checkbox"
                    value={id}
                    disabled={!option.supported}
                    checked={option.supported && selectedAccounts.includes(id)}
                    onChange={() => toggleAccount(id)}
                    className="mt-1 accent-forest"
                  />
                  <span className="min-w-0">
                    {accountInfo[id] ? (
                      <span className={`block text-sm ${option.supported ? "text-ink" : "text-ink/50"}`}>
                        {monoAccountLabel(accountInfo[id], id)}
                      </span>
                    ) : (
                      <span className="block font-mono text-xs text-ink/70">{id}</span>
                    )}
                    {option.note && <span className="block text-xs text-ink/50">{option.note}</span>}
                  </span>
                </label>
              );
            })}
          </div>
          <div>
            <label className="mb-1 block text-sm font-medium text-ink" htmlFor="sync-months">
              Період історії (місяців)
            </label>
            <input
              id="sync-months"
              type="text"
              inputMode="numeric"
              value={months}
              onChange={(e) => setMonths(normalizeIntegerInput(e.target.value))}
              onBlur={() => setMonths(String(clampInteger(months, MONTHS_MIN, MONTHS_MAX, MONTHS_DEFAULT)))}
              className="w-24 rounded-lg border border-ink/15 bg-white px-3 py-2 outline-none focus:border-forest focus:ring-1 focus:ring-forest"
            />
            <p className="mt-1 text-xs text-ink/50">
              Довша історія дає більше місяців для оцінки спроможності, але синхронізація триває довше (ліміт запитів Monobank)
            </p>
          </div>
          {error && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{error}</p>}
          <button
            onClick={handleStartSync}
            disabled={isSubmitting || selectedAccounts.length === 0}
            className="w-full rounded-lg bg-forest px-4 py-2.5 font-medium text-paper transition hover:bg-forest-light disabled:opacity-50"
          >
            {isSubmitting ? "Запускаємо..." : "Почати синхронізацію"}
          </button>
        </div>
      )}

      {step === "syncing" && status && (
        <div className="space-y-3">
          <p className="text-sm text-ink/70">
            Синхронізуємо... (ліміт запитів Monobank — приблизно 1 хвилина на місяць історії)
          </p>
          <div className="h-2 w-full overflow-hidden rounded-full bg-ink/10">
            <div
              className="h-full bg-gold transition-all"
              style={{
                width: `${status.chunks_total ? (status.chunks_done / status.chunks_total) * 100 : 0}%`,
              }}
            />
          </div>
          <p className="font-mono text-xs text-ink/50">
            {status.chunks_done} / {status.chunks_total} • {status.status}
          </p>
          {error && <p className="rounded-lg bg-brick/10 px-3 py-2 text-sm text-brick">{error}</p>}
        </div>
      )}

      {step === "done" && (
        <div className="space-y-4 text-center">
          <p className="font-display text-xl text-forest">Готово!</p>
          <p className="text-sm text-ink/70">Транзакції синхронізовано й категоризовано.</p>
          {status?.duplicates_removed > 0 && (
            <p className="text-sm text-ink/70">
              З них {status.duplicates_removed} виявилися дублікатами вже наявних транзакцій —
              видалено автоматично.
            </p>
          )}
          <button
            onClick={onDone}
            className="w-full rounded-lg bg-gold px-4 py-2.5 font-medium text-ink transition hover:bg-gold-light"
          >
            Перейти до огляду
          </button>
        </div>
      )}
    </div>
  );
}
