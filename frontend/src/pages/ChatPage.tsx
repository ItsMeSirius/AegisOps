import React, { useEffect, useRef, useState } from "react";
import {
  Bot,
  ExternalLink,
  Info,
  Send,
  ShieldCheck,
  Sparkles,
  User as UserIcon,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ApiError, listTickets, sendChatMessage } from "@/lib/api";
import { isStaffRole } from "@/lib/constants";
import type { TicketSummary, User } from "@/types/api";

interface ChatPageProps {
  user: User;
  onNavigate: (path: string) => void;
}

interface ChatEntry {
  id: string;
  role: "user" | "assistant";
  content: string;
  referencedTicketNumbers?: string[];
  suggestedFollowups?: string[];
  isFallback?: boolean;
  provider?: string;
  model?: string;
  timestamp: string;
}

export function ChatPage({ user, onNavigate }: ChatPageProps) {
  const [tickets, setTickets] = useState<TicketSummary[]>([]);
  const [selectedTicketId, setSelectedTicketId] = useState<string>("__none__");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatEntry[]>([
    {
      id: "welcome",
      role: "assistant",
      content:
        "Hello! I am the Kestrel Softwares Authorized AI Support Assistant. Ask about troubleshooting steps, diagnostic findings, or status updates on tickets within your RBAC scope.",
      timestamp: new Date().toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      }),
    },
  ]);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const staff = isStaffRole(user.role);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  useEffect(() => {
    let active = true;
    listTickets({ sort_by: "created_at", sort_dir: "desc" })
      .then((res) => {
        if (active) setTickets(res.items);
      })
      .catch(() => {
        // chat still works without preloaded ticket dropdown
      });
    return () => {
      active = false;
    };
  }, []);

  const submitPrompt = async (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed || sending) return;

    setError(null);
    const userMsg: ChatEntry = {
      id: `u-${Date.now()}`,
      role: "user",
      content: trimmed,
      timestamp: new Date().toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      }),
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setSending(true);

    try {
      const res = await sendChatMessage({
        message: trimmed,
        ticket_id: selectedTicketId === "__none__" ? null : selectedTicketId,
      });
      const aiMsg: ChatEntry = {
        id: `a-${Date.now()}`,
        role: "assistant",
        content: res.reply,
        referencedTicketNumbers: res.referenced_ticket_numbers,
        suggestedFollowups: res.suggested_followups,
        isFallback: res.is_fallback,
        provider: res.provider,
        model: res.model,
        timestamp: new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
        }),
      };
      setMessages((prev) => [...prev, aiMsg]);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "Chat request failed. Check backend connectivity."
      );
    } finally {
      setSending(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void submitPrompt(input);
  };

  const resolveTicketIdByNumber = (ticketNumber: string): string | null => {
    const found = tickets.find(
      (t) => t.ticket_number.toLowerCase() === ticketNumber.toLowerCase()
    );
    return found ? found.id : null;
  };

  return (
    <div className="space-y-4 max-w-5xl mx-auto">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-900">
            Authorized AI Support Assistant
          </h2>
          <p className="text-sm text-slate-500">
            Context-aware troubleshooting assistant grounded in authorized ticket telemetry.
          </p>
        </div>

        <div className="w-full sm:w-80">
          <Select value={selectedTicketId} onValueChange={setSelectedTicketId}>
            <SelectTrigger aria-label="Scope chat to specific ticket">
              <SelectValue placeholder="Scope to ticket (optional)" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__none__">
                All Authorized Tickets (General Scope)
              </SelectItem>
              {tickets.map((t) => (
                <SelectItem key={t.id} value={t.id}>
                  {t.ticket_number} — {t.subject.slice(0, 42)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* RBAC Boundary Notice */}
      <div className="flex items-start gap-2.5 rounded-2xl border border-[#CEDAE8] bg-[#E6ECF3]/60 px-4 py-3 text-xs text-[#1D3557]">
        <ShieldCheck className="h-4 w-4 shrink-0 text-[#1D3557] mt-0.5" />
        <div>
          <span className="font-semibold">
            Scoped to tickets you are authorized to view:
          </span>{" "}
          {staff
            ? "Your Engineer/Administrator role permits context across all enterprise tickets while strictly redacting secrets and rejecting prompt injection."
            : "Your Employee role strictly limits context to tickets you submitted. Requests referencing other employees' incidents are blocked by backend RBAC."}
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">
          <Info className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <Card className="flex flex-col h-[calc(100vh-290px)] min-h-[440px]">
        <CardHeader className="border-b border-black/[0.06] py-3 px-5 flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm font-medium flex items-center gap-2">
            <Bot className="h-4 w-4 text-[#111111]" />
            Support Conversation
          </CardTitle>
          {selectedTicketId !== "__none__" && (
            <Badge variant="info">
              Scoped to{" "}
              {tickets.find((t) => t.id === selectedTicketId)?.ticket_number ?? "Ticket"}
            </Badge>
          )}
        </CardHeader>

        <CardContent className="flex-1 overflow-y-auto p-5 space-y-4">
          {messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex gap-3 ${
                msg.role === "user" ? "justify-end" : "justify-start"
              }`}
            >
              {msg.role === "assistant" && (
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#ECEBE8] text-[#111111]">
                  <Bot className="h-4 w-4" />
                </div>
              )}

              <div
                className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm space-y-2 ${
                  msg.role === "user"
                    ? "bg-[#111111] text-white"
                    : "border border-black/[0.07] bg-[#F8F7F5] text-[#292524]"
                }`}
              >
                <div className="whitespace-pre-wrap leading-relaxed">
                  {msg.content}
                </div>

                {msg.role === "assistant" && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    {msg.provider && (
                      <Badge variant="outline" className="text-[10px]">
                        {msg.provider}
                        {msg.model ? ` · ${msg.model}` : ""}
                      </Badge>
                    )}
                    {msg.isFallback && (
                      <Badge variant="warning" className="text-[10px]">
                        Heuristic Fallback
                      </Badge>
                    )}
                    {msg.referencedTicketNumbers?.map((num) => {
                      const matchedId = resolveTicketIdByNumber(num);
                      return (
                        <button
                          key={num}
                          type="button"
                          onClick={() => {
                            if (matchedId) onNavigate(`/tickets/${matchedId}`);
                          }}
                          className="inline-flex items-center gap-1 rounded-full border border-black/[0.12] bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-[#111111] hover:bg-[#ECEBE8]"
                        >
                          {num}
                          {matchedId && <ExternalLink className="h-3 w-3" />}
                        </button>
                      );
                    })}
                  </div>
                )}

                {msg.role === "assistant" &&
                  msg.suggestedFollowups &&
                  msg.suggestedFollowups.length > 0 && (
                    <div className="pt-2 border-t border-slate-200/80 space-y-1.5">
                      <div className="text-[11px] font-medium text-slate-500 flex items-center gap-1">
                        <Sparkles className="h-3 w-3" />
                        Suggested follow-ups
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {msg.suggestedFollowups.map((followup) => (
                          <button
                            key={followup}
                            type="button"
                            onClick={() => void submitPrompt(followup)}
                            disabled={sending}
                            className="rounded-full border border-black/[0.1] bg-white px-3 py-1 text-xs text-[#4A4A45] hover:border-[#111111]/40 hover:text-[#111111] transition-colors"
                          >
                            {followup}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                <div
                  className={`text-[10px] ${
                    msg.role === "user" ? "text-white/60" : "text-[#8A8A84]"
                  }`}
                >
                  {msg.timestamp}
                </div>
              </div>

              {msg.role === "user" && (
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-700">
                  <UserIcon className="h-4 w-4" />
                </div>
              )}
            </div>
          ))}
          <div ref={messagesEndRef} />
        </CardContent>

        <form
          onSubmit={handleSubmit}
          className="border-t border-slate-200 bg-white p-3.5 flex items-center gap-2 rounded-b-lg"
        >
          <Input
            placeholder="Ask about an incident diagnosis, remediation status, or troubleshooting guidance..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={sending}
          />
          <Button type="submit" disabled={sending || !input.trim()}>
            <Send className="h-4 w-4" />
            {sending ? "Sending..." : "Send"}
          </Button>
        </form>
      </Card>
    </div>
  );
}
