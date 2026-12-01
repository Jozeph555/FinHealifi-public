import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import api from "../services/api";
import { demoDateText } from "../utils/debtPlan";
import AllSectionsMenu from "./AllSectionsMenu";

export default function Layout({ children }) {
  const { logout } = useAuth();
  const navigate = useNavigate();
  // Помітка, якщо сервер працює з демонстраційною датою (APP_TODAY_OVERRIDE).
  const [demoText, setDemoText] = useState(null);

  useEffect(() => {
    api
      .get("/debt/today")
      .then((res) => setDemoText(demoDateText(res.data)))
      .catch(() => setDemoText(null));
  }, []);

  function handleLogout() {
    logout();
    navigate("/login");
  }

  return (
    <div className="min-h-screen bg-paper">
      <header className="border-b border-ink/10 bg-white">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Link to="/" className="font-display text-lg font-semibold text-forest hover:text-forest-light">
              FinHealifi
            </Link>
            {demoText && (
              <span className="rounded-full bg-gold/20 px-2.5 py-0.5 text-xs font-medium text-ink/80">
                {demoText}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1">
            <AllSectionsMenu />
            <button
              onClick={handleLogout}
              className="whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium text-ink/50 transition hover:bg-brick/10 hover:text-brick"
            >
              Вийти
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl px-4 py-8">{children}</main>
    </div>
  );
}
