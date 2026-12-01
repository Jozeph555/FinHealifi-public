"""
Вимірювання часу побудови плану погашення боргів.

Вимірює app.services.debt_optimizer.optimize_debt_repayment_async — сервісну
функцію, яку викликає POST /debt/optimize: три евристики, MILP (PuLP + CBC) в
окремому потоці з лімітом часу і запасний план avalanche (fallback=True), якщо
розв'язок не Optimal. Без HTTP і без БД; код app/ не змінюється, ліміт CBC —
MILP_TIME_LIMIT_SEC з app.core.config як є. Жоден запуск не відкидається.

Портфелі синтетичні й детерміновані: генератор random.Random(seed). Ставки
8–45 % річних, змішані revolving (мінімум 4 % від балансу, не менше 200 грн) та
installment (ануїтетний платіж за строк 12–60 міс.).

Набори:

- v1: 2, 3, 5, 8, 12 боргів × 60 міс. і 12 × 24 міс.; бюджет = сума мінімальних
  платежів × (1 + 15–30 %); 3 прогрівальні + 30 вимірюваних запусків на
  конфігурацію. Вивід: results/benchmark_plan_time.csv і .md.
- v2: 12 боргів × 60 міс., бюджет = сума мінімальних × k для кожного k з
  V2_BUDGET_FACTORS; 3 прогрівальні + 50 вимірюваних портфелів на k (ті самі 50
  портфелів для всіх k). Для кожного запуску — сирий результат CBC (статус і
  цільова функція — сума відсотків за горизонт), сума відсотків avalanche і
  різниця у %. Далі важкий випадок: портфель з набору зі статусом CBC не
  Optimal і найбільшою різницею до avalanche (якщо таких немає — найповільніший)
  30 разів поспіль на однаковому вході. Сирі дані кожного середовища —
  results/benchmark_plan_time_v2_<мітка>.csv; --report зводить усі середовища в
  results/benchmark_plan_time_v2.csv і .md з перцентилями й кореляціями.

Сирий результат CBC до підстановки avalanche знімає обгортка над
debt_optimizer.optimize_milp, встановлена лише в процесі цього скрипта.

Запуск з кореня репозиторію:
    python -m scripts.benchmark_plan_time                       # v1
    python -m scripts.benchmark_plan_time --suite v2 --env-label host
    python -m scripts.benchmark_plan_time --suite v2 --env-label docker \\
        --hard-case results/benchmark_plan_time_hard_case.json
    python -m scripts.benchmark_plan_time --report
"""
import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pulp

from app.core.config import MILP_TIME_LIMIT_SEC
from app.services import debt_optimizer
from app.services.debt_optimizer import optimize_debt_repayment_async
from app.services.debt_rules import debt_min_payment
from app.services.milp_optimizer import MILP_TIMEOUT_GRACE_SEC

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "results"
CSV_PATH = OUT_DIR / "benchmark_plan_time.csv"
MD_PATH = OUT_DIR / "benchmark_plan_time.md"
V2_CSV_PATH = OUT_DIR / "benchmark_plan_time_v2.csv"
V2_MD_PATH = OUT_DIR / "benchmark_plan_time_v2.md"
HARD_CASE_PATH = OUT_DIR / "benchmark_plan_time_hard_case.json"

# (кількість боргів, горизонт у місяцях)
CONFIGS = [(2, 60), (3, 60), (5, 60), (8, 60), (12, 60), (12, 24)]
WARMUP_RUNS = 3
MEASURED_RUNS = 30
SEED_BASE = 10_000
WARMUP_SEED_OFFSET = 9_000

V2_N_DEBTS = 12
V2_MONTHS = 60
V2_BUDGET_FACTORS = (1.05, 1.15, 1.30, 1.60)
V2_MEASURED_RUNS = 50
HARD_CASE_REPEATS = 30

ANNUAL_RATE_RANGE = (0.08, 0.45)
BUDGET_MARKUP_RANGE = (0.15, 0.30)
REVOLVING_BALANCE_RANGE = (5_000, 80_000)
INSTALLMENT_BALANCE_RANGE = (10_000, 250_000)
INSTALLMENT_TERM_RANGE = (12, 60)
REVOLVING_SHARE = 0.5
PAID_OFF_EPS = 0.01

CORRELATION_FEATURES = {
    "k": "k (бюджет / сума мінімальних)",
    "debts_closed": "боргів закрито за горизонт",
    "months_to_payoff": "місяців до повного погашення",
    "min_rate_gap_pp": "мін. різниця сусідніх ставок, п.п.",
    "rate_std_pp": "стандартне відхилення ставок, п.п.",
    "n_revolving": "кількість revolving-боргів",
}


def make_debts(n_debts: int, rng: random.Random) -> list[dict]:
    """Складає синтетичні борги у форматі optimize_debt_repayment_async."""
    debts = []
    for k in range(n_debts):
        r = rng.uniform(*ANNUAL_RATE_RANGE) / 12
        if rng.random() < REVOLVING_SHARE:
            balance = round(rng.uniform(*REVOLVING_BALANCE_RANGE), 2)
            debts.append({"name": f"debt_{k + 1}", "balance": balance, "monthly_rate": r,
                          "debt_type": "revolving", "min_payment": None})
        else:
            balance = round(rng.uniform(*INSTALLMENT_BALANCE_RANGE), 2)
            term = rng.randint(*INSTALLMENT_TERM_RANGE)
            annuity = round(balance * r / (1 - (1 + r) ** -term), 2)
            debts.append({"name": f"debt_{k + 1}", "balance": balance, "monthly_rate": r,
                          "debt_type": "installment", "min_payment": annuity})
    return debts


def min_payments_total(debts: list[dict]) -> float:
    """Повертає суму поточних мінімальних платежів за правилами debt_rules."""
    return sum(debt_min_payment(d["debt_type"], d["balance"], d["monthly_rate"], d["min_payment"])
               for d in debts)


def make_portfolio(n_debts: int, seed: int) -> tuple[list[dict], float, float]:
    """Складає портфель набору v1: борги, бюджет і частку бюджету понад мінімальні.

    Returns:
        (борги, бюджет, частка бюджету понад суму мінімальних платежів).
    """
    rng = random.Random(seed)
    debts = make_debts(n_debts, rng)
    markup = rng.uniform(*BUDGET_MARKUP_RANGE)
    return debts, round(min_payments_total(debts) * (1 + markup), 2), markup


def _outcome(milp: dict) -> str:
    """Підсумок запуску з погляду ендпойнта: optimal, fallback або no_plan."""
    if milp.get("fallback"):
        return "fallback"
    if milp["status"] == "Optimal":
        return "optimal"
    return "no_plan"


async def run_once(n_debts: int, months: int, seed: int) -> dict:
    """Будує план для одного портфеля набору v1 і повертає рядок сирих даних.

    Виняток із optimize_debt_repayment_async (немає ні розв'язку, ні запасного
    плану) записується як status=<клас винятку>, outcome=no_plan.
    """
    debts, budget, markup = make_portfolio(n_debts, seed)
    t0 = time.perf_counter()
    try:
        strategies = await optimize_debt_repayment_async(debts, budget, months)
        elapsed = time.perf_counter() - t0
        milp = strategies["milp"]
        status = milp["status"]
        fallback = bool(milp.get("fallback", False))
        outcome = _outcome(milp)
        months_to_payoff = milp["months_to_payoff"]
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        status, fallback, outcome, months_to_payoff = type(exc).__name__, False, "no_plan", None
    return {
        "n_debts": n_debts,
        "months": months,
        "seed": seed,
        "n_revolving": sum(d["debt_type"] == "revolving" for d in debts),
        "budget_markup": round(markup, 4),
        "elapsed_sec": round(elapsed, 4),
        "status": status,
        "fallback": fallback,
        "outcome": outcome,
        "months_to_payoff": months_to_payoff,
    }


class RawMilpRecorder:
    """Обгортка над debt_optimizer.optimize_milp, що зберігає сирий результат CBC.

    Після install() optimize_debt_repayment_async викликає обгортку замість
    optimize_milp; last — результат останнього розв'язання або None, якщо
    розв'язання не повернулося (виняток або зовнішній таймаут).
    """

    def __init__(self):
        self.original = debt_optimizer.optimize_milp
        self.last = None

    def install(self) -> None:
        """Підміняє optimize_milp в модулі debt_optimizer обгорткою."""
        debt_optimizer.optimize_milp = self._wrapped

    def _wrapped(self, *args):
        result = self.original(*args)
        self.last = result
        return result


def _schedule_hash(milp: dict) -> str:
    """Повертає короткий хеш розкладу платежів MILP-розв'язку."""
    payload = json.dumps([m["payments"] for m in milp["monthly_log"]], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def portfolio_features(debts: list[dict], budget: float) -> dict:
    """Повертає властивості портфеля для аналізу кореляцій."""
    annual_pp = sorted(d["monthly_rate"] * 12 * 100 for d in debts)
    gaps = [b - a for a, b in zip(annual_pp, annual_pp[1:])]
    return {
        "n_revolving": sum(d["debt_type"] == "revolving" for d in debts),
        "total_balance": round(sum(d["balance"] for d in debts), 2),
        "min_payments_total": round(min_payments_total(debts), 2),
        "budget": round(budget, 2),
        "min_rate_gap_pp": round(min(gaps), 4) if gaps else None,
        "rate_std_pp": round(statistics.pstdev(annual_pp), 4),
    }


async def run_once_v2(recorder: RawMilpRecorder, debts: list[dict], budget: float, months: int) -> dict:
    """Будує план, повертає час, статуси, цільову функцію CBC і різницю до avalanche.

    diff_vs_avalanche_pct = (відсотки MILP − відсотки avalanche) / відсотки
    avalanche × 100; від'ємне значення — MILP дешевший.
    """
    recorder.last = None
    t0 = time.perf_counter()
    try:
        strategies = await optimize_debt_repayment_async(debts, budget, months)
        elapsed = time.perf_counter() - t0
        milp = strategies["milp"]
        status, fallback, outcome = milp["status"], bool(milp.get("fallback", False)), _outcome(milp)
        avalanche_obj = strategies["avalanche"]["total_interest_paid"]
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        status, fallback, outcome = type(exc).__name__, False, "no_plan"
        avalanche_obj = debt_optimizer.simulate_strategy(debts, budget, months, "avalanche")["total_interest_paid"]
    raw = recorder.last
    row = {
        "elapsed_sec": round(elapsed, 4),
        "cbc_status": raw["status"] if raw else "",
        "status": status,
        "fallback": fallback,
        "outcome": outcome,
        "milp_objective": raw["total_interest_paid"] if raw else "",
        "avalanche_objective": avalanche_obj,
        "diff_vs_avalanche_pct": "",
        "months_to_payoff": (raw["months_to_payoff"] or "") if raw else "",
        "debts_closed": (sum(b <= PAID_OFF_EPS for b in raw["final_balances"].values())) if raw else "",
        "schedule_hash": _schedule_hash(raw) if raw else "",
    }
    if raw and avalanche_obj:
        row["diff_vs_avalanche_pct"] = round((raw["total_interest_paid"] - avalanche_obj) / avalanche_obj * 100, 4)
    return row


def percentile(values: list[float], p: float) -> float:
    """Повертає перцентиль p (0–100) з лінійною інтерполяцією (як numpy за замовчуванням)."""
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _sh(cmd: list[str], stdin: str | None = None) -> str:
    """Виконує команду й повертає stdout або порожній рядок у разі помилки."""
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def environment() -> dict:
    """Збирає опис середовища: CPU, RAM, ОС, Python, PuLP, CBC, Docker, ліміт CBC."""
    env = {}
    if sys.platform == "darwin":
        env["CPU"] = _sh(["sysctl", "-n", "machdep.cpu.brand_string"])
        env["Ядра (фізичні / логічні)"] = (f"{_sh(['sysctl', '-n', 'hw.physicalcpu'])} / "
                                          f"{_sh(['sysctl', '-n', 'hw.logicalcpu'])}")
        mem = _sh(["sysctl", "-n", "hw.memsize"])
        env["RAM"] = f"{int(mem) / 2**30:.0f} ГБ" if mem.isdigit() else "?"
        env["ОС"] = f"macOS {_sh(['sw_vers', '-productVersion'])} ({platform.machine()})"
    else:
        model = ""
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith(("model name", "cpu model")):
                    model = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
        env["CPU"] = model or platform.processor() or platform.machine()
        env["Ядра (логічні, видимі процесу)"] = str(len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity")
                                                   else os.cpu_count())
        env["RAM"] = "?"
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal"):
                    env["RAM"] = f"{int(line.split()[1]) / 2**20:.1f} ГБ"
        except OSError:
            pass
        env["ОС"] = f"{platform.system()} {platform.release()} ({platform.machine()})"
    env["Python"] = platform.python_version()
    env["PuLP"] = pulp.__version__
    cbc_path = pulp.PULP_CBC_CMD().path
    cbc_banner = _sh([cbc_path], stdin="quit\n")
    cbc_version = next((ln.split(":", 1)[1].strip() for ln in cbc_banner.splitlines()
                        if ln.startswith("Version")), "?")
    cbc_arch = _sh(["file", "-b", cbc_path])
    cbc_rel = cbc_path.split("solverdir/")[-1]
    env["CBC"] = f"{cbc_version} (бінарник з PuLP: {cbc_rel}; {cbc_arch or 'тип не визначено'})"
    if "x86_64" in cbc_arch and platform.machine() == "arm64":
        env["CBC"] += "; виконується через Rosetta 2"
    env["Docker"] = "так" if Path("/.dockerenv").exists() else "ні"
    if Path("/.dockerenv").exists() and os.getenv("BENCH_DOCKER_IMAGE"):
        env["Образ Docker"] = os.environ["BENCH_DOCKER_IMAGE"]
    env["Ліміт CBC (timeLimit)"] = f"{MILP_TIME_LIMIT_SEC:g} с" + (
        " (з MILP_TIME_LIMIT_SEC у середовищі)" if os.getenv("MILP_TIME_LIMIT_SEC") else " (значення за замовчуванням)")
    env["Загальний ліміт очікування потоку"] = f"{MILP_TIME_LIMIT_SEC + MILP_TIMEOUT_GRACE_SEC:g} с"
    env["Дата запуску (UTC)"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    return env


def summarize(rows: list[dict]) -> list[dict]:
    """Рахує по кожній конфігурації v1 n, p50, p95, max і частки статусів."""
    out = []
    for n_debts, months in CONFIGS:
        sub = [r for r in rows if r["n_debts"] == n_debts and r["months"] == months]
        times = [r["elapsed_sec"] for r in sub]
        n = len(sub)
        out.append({
            "n_debts": n_debts,
            "months": months,
            "n": n,
            "p50": percentile(times, 50),
            "p95": percentile(times, 95),
            "max": max(times),
            "optimal": sum(r["status"] == "Optimal" for r in sub) / n,
            "time_limit": sum(r["status"] == "Time Limit" for r in sub) / n,
            "fallback": sum(r["fallback"] for r in sub) / n,
            "other": sorted({r["status"] for r in sub} - {"Optimal", "Time Limit"}),
            "no_plan": sum(r["outcome"] == "no_plan" for r in sub),
        })
    return out


def write_markdown(summary: list[dict], env: dict) -> None:
    """Записує results/benchmark_plan_time.md: методика, таблиця, середовище."""
    lines = [
        "# Час побудови плану погашення боргів",
        "",
        "Вимірювана функція: `optimize_debt_repayment_async` (шлях POST /debt/optimize без HTTP і БД: "
        "евристики + MILP у окремому потоці + запасний план avalanche).",
        f"На конфігурацію: {WARMUP_RUNS} прогрівальні запуски (не враховано) + {MEASURED_RUNS} вимірюваних, "
        f"кожен на окремому синтетичному портфелі (seed = {SEED_BASE}·n + i, i = 0…{MEASURED_RUNS - 1}). "
        "Час — `time.perf_counter`, секунди. Викиди не відкидалися.",
        "",
        "| Боргів | Горизонт, міс. | n | p50, с | p95, с | max, с | Optimal | Time Limit | Fallback | Інші статуси | Без плану |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for s in summary:
        lines.append(
            f"| {s['n_debts']} | {s['months']} | {s['n']} | {s['p50']:.3f} | {s['p95']:.3f} | {s['max']:.3f} | "
            f"{s['optimal']:.0%} | {s['time_limit']:.0%} | {s['fallback']:.0%} | "
            f"{', '.join(s['other']) or '—'} | {s['no_plan']} |"
        )
    lines += ["", "## Середовище", ""]
    lines += [f"- **{k}:** {v}" for k, v in env.items()]
    lines.append("")
    MD_PATH.write_text("\n".join(lines), encoding="utf-8")


async def main_v1() -> None:
    """Проганяє набір v1 і записує CSV та Markdown."""
    OUT_DIR.mkdir(exist_ok=True)
    env = environment()
    rows = []
    for n_debts, months in CONFIGS:
        for w in range(WARMUP_RUNS):
            await run_once(n_debts, months, SEED_BASE * n_debts + WARMUP_SEED_OFFSET + w)
        for i in range(MEASURED_RUNS):
            row = await run_once(n_debts, months, SEED_BASE * n_debts + i)
            rows.append(row)
            print(f"n={n_debts:>2} T={months} seed={row['seed']} {row['elapsed_sec']:.3f}s "
                  f"{row['status']} fallback={row['fallback']}", flush=True)

    with CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    write_markdown(summarize(rows), env)
    print(MD_PATH.read_text(encoding="utf-8"))


def _v2_portfolio(seed: int, k: float) -> tuple[list[dict], float]:
    """Повертає борги портфеля v2 і бюджет = сума мінімальних × k."""
    debts = make_debts(V2_N_DEBTS, random.Random(seed))
    return debts, round(min_payments_total(debts) * k, 2)


def _select_hard_case(rows: list[dict]) -> tuple[dict, str]:
    """Обирає важкий випадок серед рядків розгортки й пояснює правило вибору."""
    non_optimal = [r for r in rows if r["cbc_status"] != "Optimal" and r["diff_vs_avalanche_pct"] != ""]
    if non_optimal:
        pick = max(non_optimal, key=lambda r: r["diff_vs_avalanche_pct"])
        return pick, "статус CBC не Optimal і найбільша різниця до avalanche"
    return max(rows, key=lambda r: r["elapsed_sec"]), "усі розв'язки Optimal; обрано найповільніший запуск"


async def main_v2(env_label: str, hard_case_path: Path | None) -> None:
    """Проганяє набір v2 (розгортка k і важкий випадок) і пише сирий CSV середовища."""
    OUT_DIR.mkdir(exist_ok=True)
    recorder = RawMilpRecorder()
    recorder.install()
    env = environment()
    env["Мітка середовища"] = env_label
    rows = []
    for k in V2_BUDGET_FACTORS:
        for w in range(WARMUP_RUNS):
            debts, budget = _v2_portfolio(SEED_BASE * V2_N_DEBTS + WARMUP_SEED_OFFSET + w, k)
            await run_once_v2(recorder, debts, budget, V2_MONTHS)
        for i in range(V2_MEASURED_RUNS):
            seed = SEED_BASE * V2_N_DEBTS + i
            debts, budget = _v2_portfolio(seed, k)
            row = {"env": env_label, "part": "sweep", "k": k, "seed": seed, "rep": 0,
                   **portfolio_features(debts, budget),
                   **await run_once_v2(recorder, debts, budget, V2_MONTHS)}
            rows.append(row)
            print(f"[{env_label}] k={k} seed={seed} {row['elapsed_sec']:.3f}s cbc={row['cbc_status']} "
                  f"fallback={row['fallback']} diff={row['diff_vs_avalanche_pct']}", flush=True)

    if hard_case_path:
        hard = json.loads(hard_case_path.read_text(encoding="utf-8"))
    else:
        pick, rule = _select_hard_case(rows)
        debts, budget = _v2_portfolio(pick["seed"], pick["k"])
        hard = {"seed": pick["seed"], "k": pick["k"], "months": V2_MONTHS, "selection_rule": rule,
                "selected_in_env": env_label, "selection_run": {key: pick[key] for key in (
                    "elapsed_sec", "cbc_status", "milp_objective", "avalanche_objective", "diff_vs_avalanche_pct")},
                "budget": budget, "debts": debts}
        HARD_CASE_PATH.write_text(json.dumps(hard, ensure_ascii=False, indent=2), encoding="utf-8")
    for rep in range(1, HARD_CASE_REPEATS + 1):
        row = {"env": env_label, "part": "hard", "k": hard["k"], "seed": hard["seed"], "rep": rep,
               **portfolio_features(hard["debts"], hard["budget"]),
               **await run_once_v2(recorder, hard["debts"], hard["budget"], hard["months"])}
        rows.append(row)
        print(f"[{env_label}] hard rep={rep} {row['elapsed_sec']:.3f}s cbc={row['cbc_status']} "
              f"obj={row['milp_objective']} diff={row['diff_vs_avalanche_pct']}", flush=True)

    with (OUT_DIR / f"benchmark_plan_time_v2_{env_label}.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    (OUT_DIR / f"benchmark_plan_time_v2_{env_label}_env.json").write_text(
        json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


def _ranks(values: list[float]) -> list[float]:
    """Повертає ранги з середнім рангом для однакових значень."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for m in range(i, j + 1):
            ranks[order[m]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def pearson(x: list[float], y: list[float]) -> float | None:
    """Повертає коефіцієнт Пірсона або None, якщо одна з величин стала."""
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(x: list[float], y: list[float]) -> float | None:
    """Повертає коефіцієнт Спірмена (Пірсон на рангах)."""
    return pearson(_ranks(x), _ranks(y))


def _fmt_r(value: float | None) -> str:
    """Форматує коефіцієнт кореляції або «стала величина»."""
    return "стала величина" if value is None else f"{value:+.3f}"


def _read_v2_rows() -> tuple[list[dict], dict]:
    """Читає сирі CSV v2 усіх середовищ і їхні описи середовища."""
    rows, envs = [], {}
    for path in sorted(OUT_DIR.glob("benchmark_plan_time_v2_*.csv")):
        label = path.stem.removeprefix("benchmark_plan_time_v2_")
        with path.open(encoding="utf-8") as f:
            rows += list(csv.DictReader(f))
        env_path = OUT_DIR / f"benchmark_plan_time_v2_{label}_env.json"
        if env_path.exists():
            envs[label] = json.loads(env_path.read_text(encoding="utf-8"))
    num = ("k", "elapsed_sec", "milp_objective", "avalanche_objective", "diff_vs_avalanche_pct",
           "months_to_payoff", "debts_closed", "min_rate_gap_pp", "rate_std_pp", "n_revolving")
    for r in rows:
        for key in num:
            r[key] = float(r[key]) if r.get(key) not in ("", None) else None
        r["fallback"] = r["fallback"] == "True"
    return rows, envs


def report_v2() -> None:
    """Зводить сирі дані v2 усіх середовищ у benchmark_plan_time_v2.csv і .md."""
    rows, envs = _read_v2_rows()
    if not rows:
        sys.exit("Немає сирих даних v2 у results/")
    labels = list(dict.fromkeys(r["env"] for r in rows))
    with V2_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "# Час побудови плану погашення боргів, v2: щільність бюджету",
        "",
        "Вимірювана функція: `optimize_debt_repayment_async` (шлях POST /debt/optimize без HTTP і БД). "
        f"Портфель: {V2_N_DEBTS} боргів × {V2_MONTHS} міс., бюджет = сума мінімальних платежів × k. "
        f"На кожне k: {WARMUP_RUNS} прогрівальні запуски (не враховано) + {V2_MEASURED_RUNS} вимірюваних на "
        f"портфелях seed = {SEED_BASE * V2_N_DEBTS} + i, i = 0…{V2_MEASURED_RUNS - 1} (ті самі портфелі для всіх k). "
        "Час — `time.perf_counter`, секунди. Ліміт CBC не змінювався, викиди не відкидалися.",
        "",
        "Цільова функція — сума відсотків за горизонт у сирому розв'язку CBC (до можливої підстановки avalanche). "
        "Різниця до avalanche = (MILP − avalanche) / avalanche × 100 %; від'ємна — MILP дешевший.",
        "",
        "## Розгортка за k",
        "",
        "| Середовище | k | n | p50, с | p90, с | p95, с | max, с | Optimal | Time Limit | Fallback | Інші статуси | Медіана різниці до avalanche |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for label in labels:
        for k in V2_BUDGET_FACTORS:
            sub = [r for r in rows if r["env"] == label and r["part"] == "sweep" and r["k"] == k]
            if not sub:
                continue
            t = [r["elapsed_sec"] for r in sub]
            n = len(sub)
            diffs = [r["diff_vs_avalanche_pct"] for r in sub if r["diff_vs_avalanche_pct"] is not None]
            other = sorted({r["cbc_status"] or r["status"] for r in sub} - {"Optimal", "Time Limit"})
            median_diff = f"{statistics.median(diffs):+.3f} %" if diffs else "н/д"
            lines.append(
                f"| {label} | {k:.2f} | {n} | {percentile(t, 50):.3f} | {percentile(t, 90):.3f} | "
                f"{percentile(t, 95):.3f} | {max(t):.3f} | "
                f"{sum(r['cbc_status'] == 'Optimal' for r in sub) / n:.0%} | "
                f"{sum(r['cbc_status'] == 'Time Limit' for r in sub) / n:.0%} | "
                f"{sum(r['fallback'] for r in sub) / n:.0%} | {', '.join(other) or '—'} | {median_diff} |"
            )

    hard_case = json.loads(HARD_CASE_PATH.read_text(encoding="utf-8")) if HARD_CASE_PATH.exists() else None
    lines += ["", "## Важкий випадок: однаковий вхід, 30 запусків поспіль", ""]
    if hard_case:
        lines += [
            f"Вихідний портфель 12 × 60 з неоптимальним розв'язком CBC у репозиторії не зафіксовано, тому взято "
            f"заміну з розгортки: seed {hard_case['seed']}, k = {hard_case['k']} "
            f"(правило: {hard_case['selection_rule']}; обрано в середовищі «{hard_case['selected_in_env']}»). "
            "Вхід збережено в results/benchmark_plan_time_hard_case.json; усі середовища читають той самий файл.",
            "",
            "| Середовище | n | p50, с | max, с | Статуси CBC | Fallback | Різних значень цільової функції | "
            "Різних розкладів | Цільова функція, мін … макс | Різниця до avalanche, мін … макс |",
            "|---|---:|---:|---:|---|---:|---:|---:|---|---|",
        ]
        for label in labels:
            sub = [r for r in rows if r["env"] == label and r["part"] == "hard"]
            if not sub:
                continue
            t = [r["elapsed_sec"] for r in sub]
            objs = [r["milp_objective"] for r in sub if r["milp_objective"] is not None]
            diffs = [r["diff_vs_avalanche_pct"] for r in sub if r["diff_vs_avalanche_pct"] is not None]
            statuses = {}
            for r in sub:
                s = r["cbc_status"] or r["status"]
                statuses[s] = statuses.get(s, 0) + 1
            lines.append(
                f"| {label} | {len(sub)} | {percentile(t, 50):.3f} | {max(t):.3f} | "
                f"{', '.join(f'{s}: {c}' for s, c in statuses.items())} | {sum(r['fallback'] for r in sub)} | "
                f"{len(set(objs))} | {len({r['schedule_hash'] for r in sub if r['schedule_hash']})} | "
                f"{min(objs):.2f} … {max(objs):.2f} | {min(diffs):+.3f} … {max(diffs):+.3f} % |"
            )

    lines += ["", "## Кореляція властивостей портфеля з часом розв'язання (розгортка)", "",
              "Спірмен (ρ, ранги; стійкий до важкого хвоста) і Пірсон на ln(час). "
              "Разом по всіх k і окремо всередині кожного k (щоб відокремити вплив k).", ""]
    for label in labels:
        sweep = [r for r in rows if r["env"] == label and r["part"] == "sweep"]
        header = "| Властивість | ρ, усі k | r(ln t), усі k | " + " | ".join(f"ρ, k={k:.2f}" for k in V2_BUDGET_FACTORS) + " |"
        lines += [f"### {label}", "", header, "|---|" + "---:|" * (2 + len(V2_BUDGET_FACTORS))]
        for key, title in CORRELATION_FEATURES.items():
            pairs = [(r[key], r["elapsed_sec"]) for r in sweep if r[key] is not None]
            x = [p[0] for p in pairs]
            y = [p[1] for p in pairs]
            cells = [_fmt_r(spearman(x, y)), _fmt_r(pearson(x, [math.log(v) for v in y]))]
            for k in V2_BUDGET_FACTORS:
                kp = [(r[key], r["elapsed_sec"]) for r in sweep if r["k"] == k and r[key] is not None]
                cells.append("—" if key == "k" else _fmt_r(spearman([p[0] for p in kp], [p[1] for p in kp])))
            lines.append(f"| {title} (n={len(pairs)}) | " + " | ".join(cells) + " |")
        lines.append("")

    lines += ["## Запуски розгортки без плану або з нетиповим статусом CBC", "",
              "«Без плану» — розв'язок не Optimal і avalanche не підставлено: ендпойнт повернув би 503. "
              "Перевищення бюджету avalanche — найбільша за місяць різниця між сумою платежів у monthly_log "
              "і бюджетом, грн (за поточним кодом, а не на момент прогону). "
              "Для статусу Infeasible цільова функція й різниця до avalanche не мають змісту.", "",
              "| Середовище | k | seed | Статус CBC | Fallback | Підсумок | Час, с | Різниця до avalanche | "
              "Перевищення бюджету avalanche, грн |",
              "|---|---:|---:|---|---|---|---:|---:|---:|"]
    flagged = [r for r in rows if r["part"] == "sweep"
               and (r["outcome"] == "no_plan" or (r["cbc_status"] or r["status"]) not in ("Optimal", "Time Limit"))]
    for r in flagged:
        debts, budget = _v2_portfolio(int(r["seed"]), r["k"])
        avalanche = debt_optimizer.simulate_strategy(debts, budget, V2_MONTHS, "avalanche")
        over = max(sum(m["payments"].values()) - budget for m in avalanche["monthly_log"])
        diff = r["diff_vs_avalanche_pct"]
        lines.append(f"| {r['env']} | {r['k']:.2f} | {r['seed']} | {r['cbc_status'] or r['status']} | {r['fallback']} | "
                     f"{r['outcome']} | {r['elapsed_sec']:.3f} | {'' if diff is None else f'{diff:+.3f} %'} | {over:.4f} |")
    if not flagged:
        lines.append("| — | | | | | | | | |")
    lines.append("")

    lines += ["## Середовища", ""]
    for label in labels:
        lines += [f"### {label}", ""]
        lines += [f"- **{k}:** {v}" for k, v in envs.get(label, {}).items()]
        lines.append("")
    V2_MD_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(V2_MD_PATH.read_text(encoding="utf-8"))


def main() -> None:
    """Розбирає аргументи командного рядка й запускає обраний набір або звіт."""
    parser = argparse.ArgumentParser(description="Вимірювання часу побудови плану погашення боргів")
    parser.add_argument("--suite", choices=("v1", "v2"), default="v1")
    parser.add_argument("--env-label", default="host", help="мітка середовища для сирих даних v2")
    parser.add_argument("--hard-case", type=Path, help="JSON важкого випадку замість вибору з розгортки")
    parser.add_argument("--report", action="store_true", help="звести сирі дані v2 у CSV і Markdown")
    args = parser.parse_args()
    if args.report:
        report_v2()
    elif args.suite == "v2":
        asyncio.run(main_v2(args.env_label, args.hard_case))
    else:
        asyncio.run(main_v1())


if __name__ == "__main__":
    main()
