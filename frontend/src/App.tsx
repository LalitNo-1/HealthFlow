import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Loading } from "./components/ui";
import { useAuth } from "./lib/auth";
import { Approvals } from "./pages/Approvals";
import { CaseDetailPage } from "./pages/CaseDetail";
import { Cases } from "./pages/Cases";
import { ConnectorsPage } from "./pages/Connectors";
import { Controls } from "./pages/Controls";
import { Demo } from "./pages/Demo";
import { Exceptions } from "./pages/Exceptions";
import { KpisPage } from "./pages/Kpis";
import { Login } from "./pages/Login";

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Loading />;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<RequireAuth><Layout /></RequireAuth>}>
        <Route index element={<Navigate to="/cases" replace />} />
        <Route path="/cases" element={<Cases />} />
        <Route path="/cases/:id" element={<CaseDetailPage />} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/exceptions" element={<Exceptions />} />
        <Route path="/kpis" element={<KpisPage />} />
        <Route path="/connectors" element={<ConnectorsPage />} />
        <Route path="/controls" element={<Controls />} />
        <Route path="/demo" element={<Demo />} />
        <Route path="*" element={<Navigate to="/cases" replace />} />
      </Route>
    </Routes>
  );
}
