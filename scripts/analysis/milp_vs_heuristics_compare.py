"""
Порівняння MILP з евристиками на двох версіях коду: «було» і «стало».

Набір портфелів — генератор scripts/analysis/milp_vs_heuristics.py (seed 42,
200 портфелів, 2–4 борги, бюджет 1,2–2,5 від суми стартових мінімальних
платежів, горизонт 36 міс.). Евристики — simulate_strategy з app/ (варіант repo).

Режим run рахує кожен портфель на тій версії app/, що знаходиться першою в
sys.path, і пише CSV з міткою версії та шляхом до app/. Режим report зводить два
CSV у таблицю «було → стало» і пише Markdown та об'єднаний CSV.

Метрики:
  переплата — total_interest_paid стратегії, грн;
  виграш MILP, % — (переплата евристики − переплата MILP) / переплата евристики × 100;
  повна вартість — сума платежів monthly_log + кінцеві залишки, грн;
  MILP дешевший / дорожчий / рівний avalanche — за переплатою з допуском 0,01 грн;
  місяці понад бюджет — місяці monthly_log, де сума платежів у копійках (half-up)
  більша за бюджет у копійках (half-up).

Запуск з кореня репозиторію (версія app/ — з PYTHONPATH):
    PYTHONPATH=<корінь версії> python scripts/analysis/milp_vs_heuristics_compare.py run \\
        --label before --out results/milp_vs_heuristics_before.csv
    python scripts/analysis/milp_vs_heuristics_compare.py report \\
        --before results/milp_vs_heuristics_before.csv --after results/milp_vs_heuristics_after.csv
"""
import argparse
import csv
import random
import statistics
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np

SEED = 42
N_PORTFOLIOS = 200
MONTHS = 36
STRATEGIES = ("milp", "avalanche", "snowball", "minimum")
HEURISTICS = ("avalanche", "snowball", "minimum")
EQUAL_TOL_UAH = 0.01
CHANGE_THRESHOLD_PP = 0.01


def _kop(value) -> int:
    """Переводить гривні в цілі копійки, half-up."""
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def run(label: str, out: Path) -> None:
    """Рахує 200 портфелів на поточній у sys.path версії app/ і пише CSV."""
    import app
    from app.services.debt_optimizer import simulate_strategy
    from app.services.milp_optimizer import optimize_milp
    from scripts.analysis.milp_vs_heuristics import feasible_budget, synthetic_debts

    app_dir = Path(app.__file__).resolve().parent
    head = subprocess.run(["git", "-C", str(app_dir), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(app_dir), "status", "--porcelain", "--", "."],
                           capture_output=True, text=True).stdout.strip()
    rng = random.Random(SEED)
    rows = []
    for idx in range(N_PORTFOLIOS):
        debts = synthetic_debts(rng, rng.randint(2, 4))
        budget = feasible_budget(rng, debts)
        results = {"milp": optimize_milp(debts, budget, MONTHS)}
        for s in HEURISTICS:
            results[s] = simulate_strategy(debts, budget, MONTHS, s)
        row = {"label": label, "app_head": head + ("+змінено" if dirty else ""), "idx": idx,
               "n_debts": len(debts), "budget": budget, "milp_status": results["milp"]["status"]}
        for s, r in results.items():
            paid = sum(sum(m["payments"].values()) for m in r["monthly_log"])
            row[f"{s}_interest"] = r["total_interest_paid"]
            row[f"{s}_full"] = round(paid + sum(r["final_balances"].values()), 4)
            row[f"{s}_months"] = r["months_to_payoff"] if r["months_to_payoff"] is not None else ""
            row[f"{s}_over_budget_months"] = sum(
                sum(_kop(p) for p in m["payments"].values()) > _kop(budget) for m in r["monthly_log"])
        rows.append(row)
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"{label}: app = {app_dir} ({row['app_head']}), {len(rows)} портфелів → {out}")


def _read(path: Path) -> list[dict]:
    """Читає CSV режиму run, перетворюючи числові поля на float."""
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for key, value in r.items():
            if key.endswith(("_interest", "_full")) or key == "budget":
                r[key] = float(value)
            elif key.endswith("_over_budget_months"):
                r[key] = int(value)
    return rows


def _win(row: dict, heuristic: str) -> float:
    """Виграш MILP у % від переплати евристики (нульовий знаменник дає 0)."""
    h = row[f"{heuristic}_interest"]
    return (h - row["milp_interest"]) / h * 100 if h > 0 else 0.0


def _pcts(values: list[float]) -> tuple[float, float, float]:
    """Повертає медіану, p5 і p95 (numpy, лінійна інтерполяція)."""
    return float(np.median(values)), float(np.percentile(values, 5)), float(np.percentile(values, 95))


def _metrics(rows: list[dict]) -> dict[str, float]:
    """Рахує всі метрики звіту для одного набору рядків."""
    m = {}
    for s in STRATEGIES:
        for kind, title in (("interest", "переплата"), ("full", "повна вартість")):
            med, p5, p95 = _pcts([r[f"{s}_{kind}"] for r in rows])
            m[f"{title}, {s}, грн: медіана"] = med
            m[f"{title}, {s}, грн: p5"] = p5
            m[f"{title}, {s}, грн: p95"] = p95
    for h in HEURISTICS:
        med, p5, p95 = _pcts([_win(r, h) for r in rows])
        m[f"виграш MILP над {h}, %: медіана"] = med
        m[f"виграш MILP над {h}, %: p5"] = p5
        m[f"виграш MILP над {h}, %: p95"] = p95
    diffs = [r["milp_interest"] - r["avalanche_interest"] for r in rows]
    n = len(rows)
    m["MILP дешевший за avalanche (> 1 коп.), %"] = sum(d < -EQUAL_TOL_UAH for d in diffs) / n * 100
    m["MILP дорожчий за avalanche (> 1 коп.), %"] = sum(d > EQUAL_TOL_UAH for d in diffs) / n * 100
    m["MILP рівний avalanche (± 1 коп.), %"] = sum(abs(d) <= EQUAL_TOL_UAH for d in diffs) / n * 100
    m["статус MILP Optimal, %"] = sum(r["milp_status"] == "Optimal" for r in rows) / n * 100
    for s in STRATEGIES:
        over = [r[f"{s}_over_budget_months"] for r in rows]
        m[f"{s}: портфелів з місяцем понад бюджет"] = sum(v > 0 for v in over)
        m[f"{s}: місяців понад бюджет (разом)"] = sum(over)
    return m


def _fmt(value: float) -> str:
    """Форматує число з чотирма знаками після коми."""
    return f"{value:,.4f}".replace(",", " ")


def report(before_path: Path, after_path: Path, md_path: Path, csv_path: Path) -> None:
    """Зводить «було» і «стало» в Markdown і об'єднаний CSV."""
    before, after = _read(before_path), _read(after_path)
    same_set = all(
        (b["n_debts"], b["budget"]) == (a["n_debts"], a["budget"]) for b, a in zip(before, after)
    ) and len(before) == len(after)
    mb, ma = _metrics(before), _metrics(after)

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(before[0].keys()))
        writer.writeheader()
        writer.writerows(before + after)

    lines = [
        "# MILP проти евристик: до і після переведення платежів плану в цілі копійки",
        "",
        f"Набір: генератор `scripts/analysis/milp_vs_heuristics.py`, seed {SEED}, {N_PORTFOLIOS} портфелів, "
        f"горизонт {MONTHS} міс.; евристики — `simulate_strategy` (варіант repo).",
        f"Було: app/ {before[0]['app_head']}; стало: app/ {after[0]['app_head']}. "
        f"Набір портфелів однаковий в обох прогонах (кількість боргів і бюджет): {'так' if same_set else 'НІ'}.",
        "",
        "Переплата — `total_interest_paid`; виграш MILP — (переплата евристики − переплата MILP) / переплата "
        "евристики × 100; повна вартість — платежі з `monthly_log` + кінцеві залишки. "
        f"«Рівний» — |різниця переплат| ≤ {EQUAL_TOL_UAH} грн.",
        "",
        "| Метрика | Було | Стало | Різниця |",
        "|---|---:|---:|---:|",
    ]
    for key in mb:
        lines.append(f"| {key} | {_fmt(mb[key])} | {_fmt(ma[key])} | {_fmt(ma[key] - mb[key])} |")

    lines += ["", "## Зміни по портфелях", "",
              "Найбільша абсолютна зміна значення одного портфеля між «було» і «стало» і кількість портфелів, "
              "де значення змінилось.", "",
              "| Поле | Макс. |Δ| | Портфелів зі зміною |", "|---|---:|---:|"]
    for s in STRATEGIES:
        for kind in ("interest", "full", "months"):
            key = f"{s}_{kind}"
            if kind == "months":
                changed = sum(b[key] != a[key] for b, a in zip(before, after))
                lines.append(f"| {key} | — | {changed} |")
                continue
            deltas = [abs(a[key] - b[key]) for b, a in zip(before, after)]
            lines.append(f"| {key} | {_fmt(max(deltas))} | {sum(d > 0 for d in deltas)} |")
    status_changed = sum(b["milp_status"] != a["milp_status"] for b, a in zip(before, after))
    lines.append(f"| milp_status | — | {status_changed} |")

    big = [k for k in mb if k.endswith("%") or "%:" in k]
    moved = [k for k in big if abs(ma[k] - mb[k]) > CHANGE_THRESHOLD_PP]
    lines += ["", f"Метрик у відсотках, що змінились більш ніж на {CHANGE_THRESHOLD_PP} п.п.: "
              f"{len(moved)}" + (f" ({', '.join(moved)})" if moved else "") + ".", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(md_path.read_text(encoding="utf-8"))


def main() -> None:
    """Розбирає аргументи й запускає режим run або report."""
    parser = argparse.ArgumentParser(description="MILP проти евристик: було → стало")
    sub = parser.add_subparsers(dest="mode", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--label", required=True)
    p_run.add_argument("--out", type=Path, required=True)
    p_rep = sub.add_parser("report")
    p_rep.add_argument("--before", type=Path, required=True)
    p_rep.add_argument("--after", type=Path, required=True)
    p_rep.add_argument("--md", type=Path, default=Path("results/milp_vs_heuristics_after_fix.md"))
    p_rep.add_argument("--csv", type=Path, default=Path("results/milp_vs_heuristics_after_fix.csv"))
    args = parser.parse_args()
    if args.mode == "run":
        run(args.label, args.out)
    else:
        report(args.before, args.after, args.md, args.csv)


if __name__ == "__main__":
    main()
