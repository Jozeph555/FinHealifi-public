"""
Середовище для сесій тестування зручності на сценарії B живого тесту радника.

Режими (з кореня репозиторію):
    python -m scripts.usability_session            # бекенд + фронтенд; друкує адресу, логін і пароль
    python -m scripts.usability_session --reset    # скидає й заново будує сценарії A/B/C, без моделі
    python -m scripts.usability_session --status   # план-факт сценарію B і відбиток стану, нічого не змінює

Бекенд — uvicorn на 127.0.0.1:--backend-port з DATABASE_URL на БД
finhealifi_advisor_test (перевірки scripts.advisor_live_test.check_db_url),
APP_TODAY_OVERRIDE=RUN_DATE і ADVISOR_LOG_CONTEXT=0. Ключ Anthropic застосунок
читає з .env. Фронтенд — production-збірка в frontend/dist-usability/
(frontend/vite.usability.config.js, VITE_API_URL=/api), яку роздає vite preview
на 127.0.0.1:--frontend-port і передає /api/* на бекенд. Журнал бекенду, зокрема
SQL, іде в цей термінал.

--reset і --status працюють у власному процесі через застосунок у пам'яті
(httpx.ASGITransport) і можуть виконуватися, поки сесійні сервери запущені.
Після --reset відкриті вкладки браузера отримують 401 і переходять на вхід.

Підготовка БД — див. шапку scripts/advisor_live_test.py.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from scripts import advisor_live_test as alt

REPO_ROOT = alt.REPO_ROOT
FRONTEND = REPO_ROOT / "frontend"
VITE = FRONTEND / "node_modules" / ".bin" / "vite"
VITE_CONFIG = "vite.usability.config.js"
DIST = FRONTEND / "dist-usability"
PYTHON = REPO_ROOT / ".venv" / "bin" / "python"

SCENARIO = "B"
BACKEND_PORT = 8010
FRONTEND_PORT = 5190
HOST = "127.0.0.1"
STARTUP_TIMEOUT_S = 60

# Поля, значення яких змінюються від побудови до побудови (ідентифікатори, моменти часу).
VOLATILE_SUFFIXES = ("_id", "_at")
VOLATILE_KEYS = {"id"}


# --- стан сценарію ---------------------------------------------------------------------------

def normalize(data):
    """Повертає копію JSON, де ідентифікатори й моменти часу замінено на «*», а списки впорядковано.

    Порядок елементів списку не враховується: рядки з однаковими датами
    бекенд упорядковує за ідентифікатором, а він у кожній побудові інший.
    """
    if isinstance(data, dict):
        return {k: "*" if (k in VOLATILE_KEYS or k.endswith(VOLATILE_SUFFIXES)) and v is not None else normalize(v)
                for k, v in data.items()}
    if isinstance(data, list):
        items = [normalize(v) for v in data]
        return sorted(items, key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
    return data


def fingerprint(state: dict) -> str:
    """Повертає перші 16 символів SHA-256 нормалізованого стану."""
    raw = json.dumps(normalize(state), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


async def scenario_state(api: "alt.Api") -> dict:
    """Входить як користувач сценарію і знімає відповіді GET-ендпойнтів боргів і план-факту при RUN_DATE."""
    alt.set_today(alt.RUN_DATE)
    _, body = await api.call("POST", "/auth/login", json={"email": alt.EMAILS[SCENARIO], "password": alt.PASSWORD})
    token = body["access_token"]
    state = {}
    for name, path, params in (
        ("today", "/debt/today", None),
        ("debts", "/debt", None),
        ("plan_active", "/debt/plan/active", None),
        ("plan_fact", "/debt/plan-fact", None),
        ("plan_fact_outcome", "/debt/plan-fact/outcome", None),
        ("payments", "/debt/payments", None),
    ):
        status, data = await api.call("GET", path, token, expect=None, params=params)
        state[name] = {"status": status, "body": data}
    return state


def describe(state: dict) -> list[str]:
    """Рядки звіту: залишки боргів, місяці план-факту, платежі і відбиток стану."""
    lines = [f"Сценарій {SCENARIO}, сьогодні застосунку: {state['today']['body'].get('today')}"]
    for d in state["debts"]["body"]:
        lines.append(f"  борг «{d['name']}»: залишок {d['balance']} грн")
    pf = state["plan_fact"]
    if pf["status"] != 200:
        lines.append(f"  plan-fact: HTTP {pf['status']} {pf['body']}")
    else:
        for m in pf["body"]["months"]:
            t = m["totals"]
            lines.append(f"  план-факт {m['month']}: версія №{m['version_no']}, closed={m['closed']}, "
                         f"entry_state={m['entry_state']}, план={t.get('planned_payment')}, "
                         f"внесено={t.get('actual_payment')}, різниця={t.get('payment_diff')}")
    payments = state["payments"]["body"] if state["payments"]["status"] == 200 else []
    lines.append(f"  платежів усього: {len(payments)}; " + "; ".join(
        f"{p['paid_on']} {p['amount']} грн" for p in payments))
    lines.append(f"  відбиток стану: {fingerprint(state)}")
    return lines


async def run_state_command(reset: bool) -> int:
    """Скидає й будує сценарії (reset=True) або лише знімає стан; друкує стан сценарію B."""
    env = alt.prepare_environment()
    print(f"БД: {env.db_target} (перевірку URL пройдено)")
    from app.models.database import engine
    import app.main as app_main

    engine.echo = False
    api = alt.Api(app_main.app)
    try:
        await alt.check_live_db(engine)
        if reset:
            report = await alt.reset_users(engine)
            deleted = sum(n for _, n, _ in report)
            print(f"Скидання: видалено {deleted} рядків тестових користувачів, контроль після — "
                  f"{sum(left for _, _, left in report)}")
            await alt.build_scenarios(api, alt.generate_debts())
            print("Сценарії A/B/C побудовано заново (без викликів моделі).")
        state = await scenario_state(api)
        print("\n".join(describe(state)))
        if state["plan_fact"]["status"] != 200:
            return 1
    except alt.SetupError as exc:
        print(f"Помилка: {exc}\nЯкщо користувача сценарію немає — виконай --reset.", file=sys.stderr)
        return 3
    finally:
        os.environ.pop("APP_TODAY_OVERRIDE", None)
        await api.close()
        await engine.dispose()
    return 0


# --- запуск серверів ---------------------------------------------------------------------------

def port_busy(port: int) -> bool:
    """True, якщо на HOST:port уже хтось слухає."""
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


def wait_http(url: str, proc: subprocess.Popen, timeout: float = STARTUP_TIMEOUT_S) -> None:
    """Чекає, доки url відповість, або процес завершиться.

    Raises:
        RuntimeError: процес завершився або минув timeout.
    """
    import httpx

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"процес завершився з кодом {proc.returncode} до старту ({url})")
        try:
            httpx.get(url, timeout=1)
            return
        except httpx.HTTPError:
            time.sleep(0.5)
    raise RuntimeError(f"{url} не відповів за {timeout:.0f} с")


def check_backend(base: str) -> dict:
    """Перевіряє вхід користувача сценарію і дату застосунку; повертає тіло GET /debt/today.

    Raises:
        RuntimeError: вхід не вдався або дата не RUN_DATE.
    """
    import httpx

    r = httpx.post(f"{base}/auth/login", json={"email": alt.EMAILS[SCENARIO], "password": alt.PASSWORD}, timeout=10)
    if r.status_code != 200:
        raise RuntimeError(f"вхід користувача сценарію {SCENARIO}: HTTP {r.status_code}; виконай --reset")
    token = r.json()["access_token"]
    today = httpx.get(f"{base}/debt/today", headers={"Authorization": f"Bearer {token}"}, timeout=10).json()
    if today.get("today") != alt.RUN_DATE.isoformat():
        raise RuntimeError(f"дата застосунку {today.get('today')}, очікується {alt.RUN_DATE.isoformat()}")
    return today


def run_servers(args) -> int:
    """Запускає бекенд і фронтенд, друкує дані для входу і чекає Ctrl+C."""
    env = alt.prepare_environment()
    for port in (args.backend_port, args.frontend_port):
        if port_busy(port):
            raise alt.GuardRefused(f"порт {port} зайнятий; звільни його або задай інший (--backend-port/--frontend-port)")
    if not VITE.exists():
        raise alt.GuardRefused(f"немає {VITE}: виконай npm install у frontend/")

    backend_env = dict(os.environ)
    backend_env.update({"DATABASE_URL": env.db_url, "APP_TODAY_OVERRIDE": alt.RUN_DATE.isoformat(),
                        "ADVISOR_LOG_CONTEXT": "0"})
    backend_url = f"http://{HOST}:{args.backend_port}"
    frontend_env = dict(os.environ)
    frontend_env.update({"VITE_API_URL": "/api", "USABILITY_BACKEND_URL": backend_url})
    for key in ("ANTHROPIC_API_KEY", "DATABASE_URL"):
        frontend_env.pop(key, None)

    if not args.no_build or not DIST.exists():
        print("Збірка фронтенду (vite build)...", flush=True)
        subprocess.run([str(VITE), "build", "--config", VITE_CONFIG], cwd=FRONTEND, env=frontend_env, check=True)

    procs: list[subprocess.Popen] = []

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    # SIGTERM і SIGHUP (закрите вікно терміналу) зупиняють сервери так само, як Ctrl+C.
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)

    def stop_all() -> None:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    try:
        print(f"Бекенд: {env.db_target}, APP_TODAY_OVERRIDE={alt.RUN_DATE.isoformat()}, ADVISOR_LOG_CONTEXT=0",
              flush=True)
        procs.append(subprocess.Popen(
            [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(args.backend_port)],
            cwd=REPO_ROOT, env=backend_env))
        wait_http(f"{backend_url}/", procs[0])
        check_backend(backend_url)

        procs.append(subprocess.Popen(
            [str(VITE), "preview", "--config", VITE_CONFIG, "--host", HOST, "--port", str(args.frontend_port)],
            cwd=FRONTEND, env=frontend_env, stdout=subprocess.DEVNULL))
        frontend_url = f"http://{HOST}:{args.frontend_port}"
        wait_http(f"{frontend_url}/api/", procs[1])

        print("\n" + "=" * 60)
        print(f"  Адреса:  {frontend_url}/login")
        print(f"  Логін:   {alt.EMAILS[SCENARIO]}")
        print(f"  Пароль:  {alt.PASSWORD}")
        print(f"  Дата застосунку: {alt.RUN_DATE.isoformat()}")
        print("  Між учасниками: python -m scripts.usability_session --reset")
        print("  Зупинка: Ctrl+C")
        print("=" * 60 + "\n", flush=True)

        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("Один із процесів завершився; зупиняю решту.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        stop_all()


def main() -> None:
    """Точка входу CLI."""
    parser = argparse.ArgumentParser(description="Середовище для сесій тестування зручності (сценарій B)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reset", action="store_true", help="скинути й заново побудувати сценарії, без моделі")
    mode.add_argument("--status", action="store_true", help="надрукувати стан сценарію B, нічого не змінюючи")
    parser.add_argument("--backend-port", type=int, default=BACKEND_PORT)
    parser.add_argument("--frontend-port", type=int, default=FRONTEND_PORT)
    parser.add_argument("--no-build", action="store_true", help="не перезбирати фронтенд, якщо збірка вже є")
    args = parser.parse_args()
    try:
        if args.reset or args.status:
            sys.exit(asyncio.run(run_state_command(reset=args.reset)))
        sys.exit(run_servers(args))
    except alt.GuardRefused as exc:
        print(f"Відмова: {exc}", file=sys.stderr)
        sys.exit(2)
    except RuntimeError as exc:
        print(f"Помилка запуску: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
