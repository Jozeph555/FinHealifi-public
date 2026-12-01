import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { AuthProvider, useAuth } from "./context/AuthContext";
import Layout from "./components/Layout";
import PageShell from "./components/PageShell";

import Login from "./pages/Login";
import Register from "./pages/Register";
import Onboarding from "./pages/Onboarding";
import Dashboard from "./pages/Dashboard";
import Debts from "./pages/Debts";
import AssetsHub from "./pages/AssetsHub";
import Home from "./pages/Home";
import Capacity from "./pages/Capacity";
import Transactions from "./pages/Transactions";

// shell=false — сторінка без PageShell (головна).
function ProtectedRoute({ children, shell = true }) {
  const { user, isLoading } = useAuth();
  const location = useLocation();

  if (isLoading) {
    return (
      <div className="flex h-screen items-center justify-center font-body text-forest">
        Завантаження...
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  // key: на кожному маршруті — новий PageShell зі своєю ознакою «відкрито з головної».
  return <Layout>{shell ? <PageShell key={location.pathname}>{children}</PageShell> : children}</Layout>;
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route
        path="/onboarding"
        element={
          <ProtectedRoute>
            <Onboarding />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard"
        element={
          <ProtectedRoute>
            <Dashboard />
          </ProtectedRoute>
        }
      />
      <Route
        path="/transactions"
        element={
          <ProtectedRoute>
            <Transactions />
          </ProtectedRoute>
        }
      />
      <Route
        path="/debts"
        element={
          <ProtectedRoute>
            <Debts />
          </ProtectedRoute>
        }
      />
      <Route
        path="/assets"
        element={
          <ProtectedRoute>
            <AssetsHub />
          </ProtectedRoute>
        }
      />
      <Route path="/loans" element={<Navigate to="/assets?tab=loans" replace />} />
      <Route
        path="/capacity"
        element={
          <ProtectedRoute>
            <Capacity />
          </ProtectedRoute>
        }
      />
      <Route path="/advisor" element={<Navigate to="/" replace />} />
      <Route
        path="/"
        element={
          <ProtectedRoute shell={false}>
            <Home />
          </ProtectedRoute>
        }
      />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
