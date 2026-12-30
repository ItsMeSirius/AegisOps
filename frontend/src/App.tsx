import { useCallback, useEffect, useState } from "react";
import { Layout } from "@/components/Layout";
import {
  clearStoredSession,
  fetchCurrentUser,
  fetchHealth,
  getStoredToken,
  getStoredUser,
  listApprovals,
  registerUnauthorizedHandler,
  setStoredSession,
} from "@/lib/api";
import { isStaffRole } from "@/lib/constants";
import { parseApiDate } from "@/lib/utils";
import { AdminPage } from "@/pages/AdminPage";
import { ApprovalsPage } from "@/pages/ApprovalsPage";
import { AuditLogsPage } from "@/pages/AuditLogsPage";
import { ChatPage } from "@/pages/ChatPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { LandingPage } from "@/pages/LandingPage";
import { LoginPage } from "@/pages/LoginPage";
import { TicketDetailPage } from "@/pages/TicketDetailPage";
import { TicketsPage } from "@/pages/TicketsPage";
import type { HealthResponse, User } from "@/types/api";

function getPathname(): string {
  const path = window.location.pathname || "/";
  return path === "" ? "/" : path;
}

export function App() {
  const [user, setUser] = useState<User | null>(() => {
    const token = getStoredToken();
    return token ? getStoredUser() : null;
  });
  const [checkingAuth, setCheckingAuth] = useState<boolean>(() => Boolean(getStoredToken()));
  const [sessionExpiredMsg, setSessionExpiredMsg] = useState<string | null>(null);
  const [currentPath, setCurrentPath] = useState<string>(() => getPathname());

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState(false);
  const [pendingApprovalsCount, setPendingApprovalsCount] = useState(0);

  const navigate = useCallback((path: string) => {
    const normalized = path.startsWith("/") ? path : `/${path}`;
    if (window.location.pathname !== normalized) {
      window.history.pushState({}, "", normalized);
    }
    setCurrentPath(normalized);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, []);

  useEffect(() => {
    const handlePopState = () => {
      setCurrentPath(getPathname());
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      clearStoredSession();
      setUser(null);
      setSessionExpiredMsg("Your session expired. Please sign in again.");
      navigate("/login");
    });
  }, [navigate]);

  useEffect(() => {
    const token = getStoredToken();
    if (!token) {
      setCheckingAuth(false);
      return;
    }
    let active = true;
    fetchCurrentUser()
      .then((me) => {
        if (!active) return;
        setUser(me);
        setStoredSession(token, me);
      })
      .catch(() => {
        if (!active) return;
        clearStoredSession();
        setUser(null);
      })
      .finally(() => {
        if (active) setCheckingAuth(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const h = await fetchHealth();
      setHealth(h);
      setHealthError(false);
    } catch {
      setHealthError(true);
    }
  }, []);

  const refreshPendingCount = useCallback(async () => {
    if (!user || !isStaffRole(user.role)) {
      setPendingApprovalsCount(0);
      return;
    }
    try {
      const res = await listApprovals("pending");
      const now = Date.now();
      const activeCount = res.items.filter((a) => {
        const exp = parseApiDate(a.expires_at)?.getTime() ?? Number.NaN;
        return a.status === "pending" && (Number.isNaN(exp) || exp > now);
      }).length;
      setPendingApprovalsCount(activeCount);
    } catch {
      // keep existing count on transient fetch error
    }
  }, [user]);

  useEffect(() => {
    void refreshHealth();
    const timer = window.setInterval(() => {
      void refreshHealth();
    }, 30000);
    return () => window.clearInterval(timer);
  }, [refreshHealth]);

  useEffect(() => {
    void refreshPendingCount();
    if (!user || !isStaffRole(user.role)) return;
    const timer = window.setInterval(() => {
      void refreshPendingCount();
    }, 20000);
    return () => window.clearInterval(timer);
  }, [user, refreshPendingCount]);

  const handleAuthenticated = (authedUser: User) => {
    setSessionExpiredMsg(null);
    setUser(authedUser);
    navigate("/dashboard");
  };

  const handleLogout = () => {
    clearStoredSession();
    setUser(null);
    setPendingApprovalsCount(0);
    setSessionExpiredMsg(null);
    navigate("/login");
  };

  if (checkingAuth) {
    return (
      <div className="min-h-screen bg-[#F8F7F5] flex items-center justify-center text-sm text-[#666661]">
        Verifying enterprise session...
      </div>
    );
  }

  if (!user) {
    if (currentPath === "/" && !sessionExpiredMsg) {
      return <LandingPage onNavigate={navigate} />;
    }
    return (
      <LoginPage
        onAuthenticated={handleAuthenticated}
        sessionExpiredMessage={sessionExpiredMsg}
        onBackHome={() => navigate("/")}
      />
    );
  }

  const staff = isStaffRole(user.role);

  const renderForbidden = () => (
    <div className="mx-auto max-w-lg py-16 text-center space-y-3">
      <div className="text-4xl font-semibold text-black/20">403</div>
      <h2 className="text-xl font-medium text-[#111111]">Access Restricted</h2>
      <p className="text-sm text-[#666661]">
        Your current role (<span className="font-mono">{user.role}</span>) does not have permission to view this page.
      </p>
      <button
        type="button"
        onClick={() => navigate("/dashboard")}
        className="inline-flex items-center rounded-full bg-[#111111] px-5 py-2 text-sm font-medium text-white hover:bg-[#292927]"
      >
        Return to Dashboard
      </button>
    </div>
  );

  const renderNotFound = () => (
    <div className="mx-auto max-w-lg py-16 text-center space-y-3">
      <div className="text-4xl font-semibold text-black/20">404</div>
      <h2 className="text-xl font-medium text-[#111111]">Page Not Found</h2>
      <p className="text-sm text-[#666661]">
        No view matches <span className="font-mono">{currentPath}</span>.
      </p>
      <button
        type="button"
        onClick={() => navigate("/dashboard")}
        className="inline-flex items-center rounded-full bg-[#111111] px-5 py-2 text-sm font-medium text-white hover:bg-[#292927]"
      >
        Return to Dashboard
      </button>
    </div>
  );

  const renderRoute = () => {
    if (currentPath === "/" || currentPath === "/dashboard" || currentPath === "/login") {
      return <DashboardPage user={user} onNavigate={navigate} />;
    }

    if (currentPath.startsWith("/tickets/")) {
      const id = decodeURIComponent(currentPath.slice("/tickets/".length).split("/")[0]);
      if (id) {
        return <TicketDetailPage ticketId={id} user={user} onNavigate={navigate} />;
      }
    }

    if (currentPath === "/tickets") {
      return <TicketsPage onNavigate={navigate} />;
    }

    if (currentPath.startsWith("/approvals")) {
      if (!staff) {
        return renderForbidden();
      }
      return (
        <ApprovalsPage
          user={user}
          onNavigate={navigate}
          onApprovalsChanged={() => void refreshPendingCount()}
        />
      );
    }

    if (currentPath.startsWith("/audit")) {
      if (!staff) {
        return renderForbidden();
      }
      return <AuditLogsPage />;
    }

    if (currentPath.startsWith("/chat")) {
      return <ChatPage user={user} onNavigate={navigate} />;
    }

    if (currentPath.startsWith("/admin")) {
      if (!staff) {
        return renderForbidden();
      }
      return <AdminPage user={user} />;
    }

    return renderNotFound();
  };

  if (currentPath === "/") {
    return <LandingPage onNavigate={navigate} isAuthenticated />;
  }

  return (
    <Layout
      user={user}
      currentPath={currentPath}
      onNavigate={navigate}
      onLogout={handleLogout}
      pendingApprovalsCount={pendingApprovalsCount}
      health={health}
      healthError={healthError}
    >
      {renderRoute()}
    </Layout>
  );
}

export default App;
