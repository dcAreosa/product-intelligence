import { Navigate, Route, Routes, useLocation } from "react-router";
import { AuthGate } from "../components/auth/AuthBoundaryScreens";
import { PipAppShell } from "../components/layout/PipAppShell";
import { ChannelsPage } from "../pages/ChannelsPage";
import { ComparePage } from "../pages/ComparePage";
import { DataSourcesPage } from "../pages/DataSourcesPage";
import { ProductDetailPage } from "../pages/ProductDetailPage";
import { ProductsPage } from "../pages/ProductsPage";
import { StewardshipPage } from "../pages/StewardshipPage";
import { StorePulsePage } from "../pages/StorePulsePage";

function RedirectPreservingSearch({ to }: { to: string }) {
  const location = useLocation();
  return <Navigate to={`${to}${location.search}`} replace />;
}

export function PipRoutes() {
  return (
    <AuthGate>
      <Routes>
        <Route element={<PipAppShell />}>
          <Route index element={<RedirectPreservingSearch to="/products" />} />
          <Route path="/products" element={<ProductsPage />} />
          <Route
            path="/products/:canonicalId"
            element={<ProductDetailPage />}
          />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/channels" element={<ChannelsPage />} />
          <Route path="/channels/:channel" element={<ChannelsPage />} />
          <Route path="/overview" element={<StorePulsePage />} />
          <Route path="/stewardship" element={<StewardshipPage />} />
          <Route path="/data-sources" element={<DataSourcesPage />} />
          <Route
            path="/access-denied"
            element={<Navigate to="/products" replace />}
          />
          <Route
            path="*"
            element={<RedirectPreservingSearch to="/products" />}
          />
        </Route>
      </Routes>
    </AuthGate>
  );
}
