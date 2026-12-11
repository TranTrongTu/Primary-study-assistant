import { Suspense } from "react";
import { HashRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthPage } from "./pages/AuthPage";
import { lazyPage } from "./utils/lazyPage";

// The login page is what every visit opens first, so it stays in the main bundle.
// The other pages (charts, chat, KaTeX, quizzes) load only when they are opened.
const HomePage = lazyPage(() => import("./pages/HomePage"), "HomePage");
const InteractionPage = lazyPage(
  () => import("./pages/InteractionPage"),
  "InteractionPage",
);

const PageLoading = () => (
  <div role="status" className="flex h-screen items-center justify-center text-slate-500">
    Đang tải...
  </div>
);

// 1. CHỐT KIỂM TRA (Protected Route)
const ProtectedRoute = ({ children }) => {
  const token = localStorage.getItem("token");
  if (!token) {
    return <Navigate to="/login" replace />;
  }
  return children;
};

function App() {
  return (
    <HashRouter>
      <Suspense fallback={<PageLoading />}>
      <Routes>
        {/* --- CÁC TRANG CÔNG KHAI --- */}
        <Route path="/" element={<Navigate to="/login" replace />} />
        <Route path="/login" element={<AuthPage />} />

        {/* --- CÁC TRANG NỘI BỘ --- */}
        <Route
          path="/home"
          element={
            <ProtectedRoute>
              <HomePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/dashboard"
          element={
            <ProtectedRoute>
              <HomePage />
            </ProtectedRoute>
          }
        />

        {/* Trang tương tác không có ID (Đang để Public) */}
        <Route path="/interaction" element={<InteractionPage />} />

        {/* Trang tương tác có ID (Bắt buộc đăng nhập) */}
        <Route
          path="/interaction/:interactionId"
          element={
            <ProtectedRoute>
              <InteractionPage />
            </ProtectedRoute>
          }
        />

      </Routes>
      </Suspense>
    </HashRouter>
  );
}

export default App;
