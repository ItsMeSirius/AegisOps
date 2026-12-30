import React, { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  KeyRound,
  Lock,
  ShieldCheck,
  UserPlus,
} from "lucide-react";
import { KestrelLogo } from "@/components/KestrelLogo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ApiError, login, register, setStoredSession } from "@/lib/api";
import { DEV_DEMO_ACCOUNTS } from "@/lib/constants";
import type { TokenResponse, User } from "@/types/api";

interface LoginPageProps {
  onAuthenticated: (user: User) => void;
  sessionExpiredMessage?: string | null;
  onBackHome?: () => void;
}

export function LoginPage({
  onAuthenticated,
  sessionExpiredMessage,
  onBackHome,
}: LoginPageProps) {
  const [activeTab, setActiveTab] = useState<"login" | "register">("login");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const [regFullName, setRegFullName] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regDepartment, setRegDepartment] = useState("");
  const [regPassword, setRegPassword] = useState("");

  const [loading, setLoading] = useState(false);
  const [coldStartHint, setColdStartHint] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runWithColdStartTimer = async (fn: () => Promise<void>) => {
    setColdStartHint(false);
    const timer = window.setTimeout(() => setColdStartHint(true), 4000);
    try {
      await fn();
    } finally {
      window.clearTimeout(timer);
      setColdStartHint(false);
    }
  };

  const handleAuthSuccess = (res: TokenResponse) => {
    setStoredSession(res.access_token, res.user);
    onAuthenticated(res.user);
  };

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await runWithColdStartTimer(async () => {
        const res = await login({ email: email.trim(), password });
        handleAuthSuccess(res);
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError("Unable to reach authentication service. Verify backend is running.");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await register({
        full_name: regFullName.trim(),
        email: regEmail.trim(),
        department: regDepartment.trim() || "General",
        password: regPassword,
      });
      handleAuthSuccess(res);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError("Registration failed. Verify backend connectivity.");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleDemoSignIn = async (demoEmail: string, demoPassword: string) => {
    setActiveTab("login");
    setEmail(demoEmail);
    setPassword(demoPassword);
    setError(null);
    setLoading(true);
    try {
      await runWithColdStartTimer(async () => {
        const res = await login({ email: demoEmail, password: demoPassword });
        handleAuthSuccess(res);
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError("Demo login failed. Verify backend is running on port 8000.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#F8F7F5] text-[#111111] flex flex-col justify-center py-10 px-4 sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-4xl grid grid-cols-1 lg:grid-cols-5 gap-6 items-stretch">
        {/* Left Enterprise Context Panel */}
        <div className="lg:col-span-2 rounded-3xl bg-[#141413] text-[#F8F7F5] p-7 flex flex-col justify-between shadow-[0_24px_60px_-28px_rgba(17,17,17,0.45)] border border-white/[0.06]">
          <div className="space-y-5">
            <div className="flex items-center gap-3">
              <KestrelLogo size={40} inverted className="shrink-0 shadow" />
              <div>
                <h1 className="text-lg font-semibold tracking-[-0.02em] text-white">
                  Kestrel Softwares
                </h1>
                <p className="text-xs text-white/55">
                  Autonomous IT Support &amp; Incident Operations
                </p>
              </div>
            </div>

            <p className="text-sm text-white/70 leading-relaxed">
              Enterprise incident triage, policy-gated remediation, and
              human-in-the-loop approval workflows powered by a 15-stage
              stateful LangGraph orchestration pipeline.
            </p>

            <div className="space-y-3 pt-2 text-xs text-white/70">
              <div className="flex items-start gap-2.5">
                <ShieldCheck className="h-4 w-4 text-emerald-300 shrink-0 mt-0.5" />
                <span>
                  <strong className="text-white">Parameter-Bound Approvals:</strong>{" "}
                  SHA-256 canonical hashes, single-use nonces, and expiry gates.
                </span>
              </div>
              <div className="flex items-start gap-2.5">
                <CheckCircle2 className="h-4 w-4 text-white/80 shrink-0 mt-0.5" />
                <span>
                  <strong className="text-white">Evidence-Grounded Diagnosis:</strong>{" "}
                  Separates confirmed tool findings from probable causes and assumptions.
                </span>
              </div>
              <div className="flex items-start gap-2.5">
                <Lock className="h-4 w-4 text-amber-300 shrink-0 mt-0.5" />
                <span>
                  <strong className="text-white">3-Role RBAC Isolation:</strong>{" "}
                  Scoped access for Employees, IT Support Engineers, and Administrators.
                </span>
              </div>
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-white/10 space-y-2 text-[11px] text-white/50">
            <div>
              Simulated infrastructure adapters are explicitly labeled{" "}
              <span className="font-mono text-amber-300">[SIMULATED]</span> across
              diagnostics, remediation, and verification views.
            </div>
            {onBackHome && (
              <button
                type="button"
                onClick={onBackHome}
                className="text-white/85 hover:text-white underline underline-offset-4 font-medium"
              >
                ← Back to Kestrel Softwares overview
              </button>
            )}
          </div>
        </div>

        {/* Right Auth & Dev Demo Panel */}
        <div className="lg:col-span-3 space-y-4">
          <Card className="shadow-[0_12px_36px_-20px_rgba(17,17,17,0.16)] border-black/[0.08]">
            <CardHeader className="pb-2">
              <CardTitle className="text-xl font-medium tracking-[-0.02em]">Enterprise Service Portal</CardTitle>
              <CardDescription>
                Sign in with your organization credentials or create an Employee account.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {sessionExpiredMessage && (
                <div className="flex items-start gap-2 rounded-xl border border-[#E7D8C3] bg-[#F4ECE0] p-3 text-xs text-[#6B4211]">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[#B7791F] mt-0.5" />
                  <span>{sessionExpiredMessage}</span>
                </div>
              )}

              {coldStartHint && loading && (
                <div className="flex items-start gap-2 rounded-xl border border-[#CEDAE8] bg-[#E6ECF3] p-3 text-xs text-[#1D3557]">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[#1D3557] mt-0.5" />
                  <span>
                    Waking up cloud backend server — the first request after inactivity can take ~30–60 seconds on free-tier hosting.
                  </span>
                </div>
              )}

              {error && (
                <div className="flex items-start gap-2 rounded-xl border border-[#E7CFCB] bg-[#F4E8E6] p-3 text-xs text-[#6B241D]">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[#B83227] mt-0.5" />
                  <span>{error}</span>
                </div>
              )}

              <Tabs
                value={activeTab}
                onValueChange={(v) => {
                  setError(null);
                  setActiveTab(v as "login" | "register");
                }}
              >
                <TabsList className="grid w-full grid-cols-2">
                  <TabsTrigger value="login">
                    <KeyRound className="h-3.5 w-3.5" />
                    Sign In
                  </TabsTrigger>
                  <TabsTrigger value="register">
                    <UserPlus className="h-3.5 w-3.5" />
                    Register Employee
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="login">
                  <form onSubmit={handleLoginSubmit} className="space-y-3.5">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-slate-700" htmlFor="login-email">
                        Corporate Email
                      </label>
                      <Input
                        id="login-email"
                        type="email"
                        required
                        autoComplete="email"
                        placeholder="user@enterprise.local"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                      />
                    </div>

                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-slate-700" htmlFor="login-password">
                        Password
                      </label>
                      <Input
                        id="login-password"
                        type="password"
                        required
                        autoComplete="current-password"
                        placeholder="Enter your password"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                      />
                    </div>

                    <Button type="submit" className="w-full" disabled={loading}>
                      {loading ? "Signing in..." : "Sign In to ITSM Portal"}
                    </Button>
                  </form>
                </TabsContent>

                <TabsContent value="register">
                  <form onSubmit={handleRegisterSubmit} className="space-y-3">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700" htmlFor="reg-name">
                          Full Name
                        </label>
                        <Input
                          id="reg-name"
                          required
                          placeholder="Taylor Brooks"
                          value={regFullName}
                          onChange={(e) => setRegFullName(e.target.value)}
                        />
                      </div>
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-slate-700" htmlFor="reg-dept">
                          Department
                        </label>
                        <Input
                          id="reg-dept"
                          placeholder="Product Engineering"
                          value={regDepartment}
                          onChange={(e) => setRegDepartment(e.target.value)}
                        />
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-slate-700" htmlFor="reg-email">
                        Email Address
                      </label>
                      <Input
                        id="reg-email"
                        type="email"
                        required
                        placeholder="taylor.brooks@enterprise.local"
                        value={regEmail}
                        onChange={(e) => setRegEmail(e.target.value)}
                      />
                    </div>

                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-slate-700" htmlFor="reg-password">
                        Password
                      </label>
                      <Input
                        id="reg-password"
                        type="password"
                        required
                        minLength={8}
                        placeholder="Minimum 8 characters"
                        value={regPassword}
                        onChange={(e) => setRegPassword(e.target.value)}
                      />
                    </div>

                    <p className="text-[11px] text-slate-500">
                      Self-registered accounts are always provisioned with the{" "}
                      <span className="font-semibold text-slate-700">Employee</span>{" "}
                      role; elevated roles must be granted by an Administrator.
                    </p>

                    <Button type="submit" className="w-full" disabled={loading}>
                      {loading ? "Creating account..." : "Create Employee Account"}
                    </Button>
                  </form>
                </TabsContent>
              </Tabs>
            </CardContent>
          </Card>

          {/* Interactive Demo Accounts */}
          <Card className="border-black/[0.08] bg-white">
            <CardHeader className="pb-2 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <CardTitle className="text-sm font-medium text-[#111111]">
                  Interactive Demo Accounts
                </CardTitle>
                <Badge variant="secondary">Role-Based Access Demo</Badge>
              </div>
              <CardDescription>
                One-click sign-in to inspect Employee, IT Engineer, and Administrator RBAC scopes.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-2 pt-1">
              {DEV_DEMO_ACCOUNTS.map((acct) => (
                <button
                  key={acct.role}
                  type="button"
                  disabled={loading}
                  onClick={() => handleDemoSignIn(acct.email, acct.password)}
                  className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5 rounded-xl border border-black/[0.08] bg-[#F8F7F5] px-3.5 py-2.5 text-left transition-colors hover:border-[#111111]/40 hover:bg-[#F1F0EC] focus:outline-none focus:ring-2 focus:ring-[#111111] disabled:opacity-50"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-[#111111]">
                        {acct.label}
                      </span>
                      <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                        Demo
                      </Badge>
                    </div>
                    <div className="mt-0.5 text-[11px] text-[#666661] leading-snug">
                      {acct.description}
                    </div>
                  </div>
                  <div className="font-mono text-[11px] text-[#4A4A45] shrink-0 whitespace-nowrap">
                    {acct.email}
                  </div>
                </button>
              ))}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
