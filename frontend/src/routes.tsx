import { Navigate, Outlet, type RouteObject } from "react-router";
import { AuthProvider } from "./auth/AuthProvider";
import { AppShell } from "./layout/AppShell";
import { LoginPage } from "./pages/LoginPage";
import { BatchProgressPage } from "./pages/batches/BatchProgressPage";
import { BatchesPage } from "./pages/batches/BatchesPage";
import { JobsPage, NotFoundPage } from "./pages/pages";
import { ReportDetailPage } from "./pages/report/ReportDetailPage";
import { ReportEditPage } from "./pages/report/editor/ReportEditPage";
import { ReportHistoryPage } from "./pages/report/history/ReportHistoryPage";
import { ReportsListPage } from "./pages/reports/ReportsListPage";

// Client routes. spa.py lists the same top-level paths so Flask serves index.html for them.
export const routes: RouteObject[] = [
  {
    element: (
      <AuthProvider>
        <Outlet />
      </AuthProvider>
    ),
    children: [
      { path: "login", element: <LoginPage /> },
      {
        element: <AppShell />,
        children: [
          { index: true, element: <Navigate to="/reports" replace /> },
          { path: "reports", element: <ReportsListPage /> },
          { path: "reports/:id", element: <ReportDetailPage /> },
          { path: "reports/:id/edit", element: <ReportEditPage /> },
          { path: "reports/:id/history", element: <ReportHistoryPage /> },
          { path: "batches", element: <BatchesPage /> },
          { path: "batches/:id", element: <BatchProgressPage /> },
          { path: "jobs", element: <JobsPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
