"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { BuyCreditsModal } from "@/components/BuyCreditsModal";
import { CitedText } from "@/components/CitedText";
import { CopyResponseActions } from "@/components/CopyResponseActions";
import { ManagedCapNotice } from "@/components/ManagedCapNotice";
import { PersonalizationToggle } from "@/components/PersonalizationToggle";
import { QuestionPills } from "@/components/QuestionPills";
import { api, ApiError, isRecord, streamChat } from "@/lib/api";
import { dedupeThreadMessages, shouldClearStreamError } from "@/lib/chat-messages";
import { shouldShowAssistantCopy } from "@/lib/copy-response";
import { isManagedCapCode } from "@/lib/managed-cap";
import { cleanQuestions } from "@/lib/questions";
import { assistantDisplayText, CONTINUE_MESSAGE, isStepLimitPause } from "@/lib/step-limit";
import { followupAnswerIndex, followupCacheKey, loadFollowupsOnce } from "@/lib/suggestions";
import type { ChatMessage, MemoryView, Quote, SuggestionView, ToolTrace } from "@/lib/types";

const TOOL_LABEL: Record<string, string> = {
  search_paper: "Search paper",
  get_paper_pages: "Read pages",
  web_search: "Web",
  x_search: "X",
  update_user_memory: "Memory",
};

function labelFor(tool: string): string {
  return TOOL_LABEL[tool] ?? tool;
}

function asTraceStart(data: unknown): { id: string; tool: string; args: Record<string, unknown> } | null {
  if (!isRecord(data) || typeof data.id !== "string" || typeof data.tool !== "string") return null;
  const args = isRecord(data.args) ? data.args : {};
  return { id: data.id, tool: data.tool, args };
}

export function Assistant({
  paperId,
  title,
  initialMessages,
  initialThreadId,
  quote,
  onQuoteUsed,
  onJump,
  pageCount,
}: {
  paperId: string;
  title: string;
  initialMessages: ChatMessage[];
  initialThreadId: string | null;
  quote: Quote | null;
  onQuoteUsed: () => void;
  onJump: (page: number) => void;
  pageCount?: number;
}) {
  const [messages, setMessages] = useState<ChatMessage[]>(() => dedupeThreadMessages(initialMessages));
  const [threadId, setThreadId] = useState<string | null>(initialThreadId);
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [billingBlock, setBillingBlock] = useState<{ status: number; message: string; code: string | null } | null>(
    null,
  );
  const [buyOpen, setBuyOpen] = useState(false);
  const [personalization, setPersonalization] = useState(true);
  const [memoryReady, setMemoryReady] = useState(false);
  const [openingQuestions, setOpeningQuestions] = useState<string[]>([]);
  const [followups, setFollowups] = useState<string[]>([]);
  const scroller = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const sending = useRef(false);
  const suggestionSeq = useRef(0);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages, streaming, openingQuestions, followups]);

  useEffect(() => {
    let cancelled = false;
    api<MemoryView>("/api/memory")
      .then((view) => {
        if (!cancelled) {
          setPersonalization(view.personalization);
          setMemoryReady(true);
        }
      })
      .catch(() => {
        /* Chat still works if memory cannot be loaded. */
        if (!cancelled) setMemoryReady(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!memoryReady || !personalization || streaming || messages.length > 0) {
      if (!personalization || messages.length > 0) setOpeningQuestions([]);
      return;
    }
    const seq = ++suggestionSeq.current;
    api<SuggestionView>("/api/agent/suggestions", {
      method: "POST",
      body: JSON.stringify({ paper_id: paperId, kind: "opening" }),
    })
      .then((view) => {
        if (seq !== suggestionSeq.current) return;
        setOpeningQuestions(cleanQuestions(view.questions, 3));
      })
      .catch(() => {
        if (seq === suggestionSeq.current) setOpeningQuestions([]);
      });
  }, [paperId, personalization, memoryReady, streaming, messages.length]);

  const lastMessage = messages[messages.length - 1];
  const lastPaused = Boolean(lastMessage && isStepLimitPause(lastMessage));
  const followupContent =
    lastMessage && lastMessage.role === "assistant" && lastMessage.content.trim() && !lastPaused
      ? lastMessage.content.trim()
      : null;
  const followupIndex = followupContent ? followupAnswerIndex(messages) : 0;

  useEffect(() => {
    if (!memoryReady || !personalization || streaming || !threadId || !followupContent) {
      setFollowups([]);
      return;
    }
    const key = followupCacheKey(threadId, followupIndex, followupContent);
    let cancelled = false;
    void loadFollowupsOnce(key, async () => {
      const view = await api<SuggestionView>("/api/agent/suggestions", {
        method: "POST",
        body: JSON.stringify({ paper_id: paperId, kind: "followup", thread_id: threadId }),
      });
      return cleanQuestions(view.questions, 2);
    })
      .then((questions) => {
        if (!cancelled) setFollowups(questions);
      })
      .catch(() => {
        if (!cancelled) setFollowups([]);
      });
    return () => {
      cancelled = true;
    };
  }, [paperId, threadId, personalization, memoryReady, streaming, followupContent, followupIndex]);

  async function setPersonalizationEnabled(next: boolean) {
    setPersonalization(next);
    if (!next) {
      suggestionSeq.current += 1;
      setOpeningQuestions([]);
      setFollowups([]);
    }
    try {
      const view = await api<MemoryView>("/api/memory", {
        method: "PUT",
        body: JSON.stringify({ personalization: next }),
      });
      setPersonalization(view.personalization);
    } catch {
      setPersonalization(!next);
    }
  }

  function updateAssistant(id: string, recipe: (message: ChatMessage) => ChatMessage) {
    setMessages((current) => current.map((message) => (message.id === id ? recipe(message) : message)));
  }

  async function send(override?: string) {
    if (sending.current) return;
    const text = (override ?? draft).trim();
    if (!text && !quote) return;
    sending.current = true;
    const quoted = quote ? `"${quote.text}" (p. ${quote.page})` : "";
    const content = [quoted, text].filter(Boolean).join("\n\n");
    setDraft("");
    setOpeningQuestions([]);
    setFollowups([]);
    onQuoteUsed();
    setError(null);
    setBillingBlock(null);
    const userId = `local-user-${Date.now()}`;
    const assistantId = `local-assistant-${Date.now()}`;
    setMessages((current) => [
      ...current,
      { id: userId, role: "user", content, citations: [], tool_trace: [] },
      { id: assistantId, role: "assistant", content: "", citations: [], tool_trace: [] },
    ]);
    setStreaming(true);
    const controller = new AbortController();
    abortRef.current = controller;
    let nextThreadId = threadId;
    let streamFinished = false;
    let doneOk = false;
    try {
      await streamChat(
        { paper_id: paperId, message: content, thread_id: threadId },
        (event, data) => {
          if (event === "token" && isRecord(data) && typeof data.text === "string") {
            const token = data.text;
            updateAssistant(assistantId, (message) => ({ ...message, content: message.content + token }));
          } else if (event === "tool_start") {
            const start = asTraceStart(data);
            if (!start) return;
            updateAssistant(assistantId, (message) => ({
              ...message,
              tool_trace: [
                ...message.tool_trace,
                { id: start.id, tool: start.tool, args: start.args, status: "running" },
              ],
            }));
          } else if (event === "tool_result" && isRecord(data) && typeof data.id === "string") {
            const result = data.result;
            const toolId = data.id;
            updateAssistant(assistantId, (message) => ({
              ...message,
              tool_trace: message.tool_trace.map((trace) =>
                trace.id === toolId ? { ...trace, result, status: "done" as const } : trace,
              ),
            }));
          } else if (event === "citations" && isRecord(data) && Array.isArray(data.pages)) {
            const pages = data.pages.filter((page): page is number => typeof page === "number");
            updateAssistant(assistantId, (message) => ({ ...message, citations: pages }));
          } else if (event === "error" && isRecord(data) && typeof data.message === "string") {
            setError(data.message);
          } else if (event === "done" && isRecord(data) && typeof data.thread_id === "string") {
            nextThreadId = data.thread_id;
            streamFinished = true;
            doneOk = data.ok === true;
            setThreadId(data.thread_id);
          }
        },
        controller.signal,
      );
    } catch (err) {
      if (!controller.signal.aborted) {
        if (err instanceof ApiError && isManagedCapCode(err.code)) {
          setBillingBlock({ status: err.status, message: err.message, code: err.code });
        } else if (err instanceof ApiError && (err.status === 402 || err.status === 429)) {
          setBillingBlock({ status: err.status, message: err.message, code: err.code });
        } else {
          setError(err instanceof Error ? err.message : "The assistant stopped.");
        }
      }
    } finally {
      sending.current = false;
      setStreaming(false);
      abortRef.current = null;
      if (nextThreadId && streamFinished) {
        try {
          const thread = await api<{ messages: ChatMessage[] }>(`/api/threads/${nextThreadId}`);
          const persisted = dedupeThreadMessages(thread.messages);
          setMessages(persisted);
          if (shouldClearStreamError(doneOk, persisted)) {
            setError(null);
          }
        } catch {
          setMessages((current) => dedupeThreadMessages(current));
        }
      } else {
        setMessages((current) => dedupeThreadMessages(current));
      }
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-sheet">
      <div className="border-b border-line px-4 py-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-[0.16em] text-pine">Assistant</p>
            <h2 className="truncate font-display text-lg leading-snug">{title}</h2>
          </div>
          <PersonalizationToggle
            enabled={personalization}
            disabled={streaming}
            onChange={(next) => void setPersonalizationEnabled(next)}
          />
        </div>
        <p className="mt-1 text-xs leading-5 text-muted">
          Personalization uses your memory for suggested questions and lets the assistant update that
          memory. Those extra model calls use credits on the hosted desk.
        </p>
      </div>
      <div ref={scroller} className="min-h-0 min-w-0 flex-1 space-y-5 overflow-x-hidden overflow-y-auto px-4 py-4 pb-5">
        {messages.length === 0 ? (
          <div className="space-y-3">
            <p className="text-sm leading-6 text-muted">
              Ask about a method, a figure, or a claim. Page citations jump the PDF. Highlight a
              passage and choose Ask PaperLoom to quote it.
            </p>
            <QuestionPills
              questions={openingQuestions}
              disabled={streaming}
              label="Suggested questions"
              onPick={(question) => void send(question)}
            />
          </div>
        ) : null}
        {messages.map((message, index) =>
          message.role === "user" ? (
            <div key={message.id} className="border-l-2 border-line pl-3 text-sm leading-6">
              <p className="whitespace-pre-wrap">{message.content}</p>
            </div>
          ) : (
            <AssistantTurn
              key={message.id}
              message={message}
              streaming={streaming}
              isLastMessage={index === messages.length - 1}
              onJump={onJump}
              onContinue={() => void send(CONTINUE_MESSAGE)}
              pageCount={pageCount}
            />
          ),
        )}
        {billingBlock ? (
          isManagedCapCode(billingBlock.code) ? (
            <ManagedCapNotice
              message={billingBlock.message}
              compact
              unavailable={billingBlock.code === "managed_ai_spend_unavailable"}
              busy={billingBlock.code === "managed_ai_spend_busy"}
            />
          ) : (
            <div className="rounded-xl border border-clay/30 bg-[#f8ece7] px-3 py-3 text-sm leading-6 text-ink">
              <p className="text-clay">
                {billingBlock.status === 402 ? "Payment required. " : "Daily quota reached. "}
                {billingBlock.message}
              </p>
              {billingBlock.status === 402 ? (
                <div className="mt-3 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setBuyOpen(true)}
                    className="rounded-full bg-pine px-3 py-1.5 text-sm text-sheet"
                  >
                    Buy more credits
                  </button>
                  <Link href="/settings#billing" className="rounded-full border border-line bg-sheet px-3 py-1.5 text-sm">
                    Open billing
                  </Link>
                </div>
              ) : (
                <Link href="/settings#billing" className="mt-2 inline-block underline">
                  Open billing
                </Link>
              )}
              <BuyCreditsModal open={buyOpen} onClose={() => setBuyOpen(false)} />
            </div>
          )
        ) : null}
        {error ? <p className="text-sm text-clay">{error}</p> : null}
        {!streaming && !lastPaused && messages.length > 0 && messages[messages.length - 1]?.role === "assistant" ? (
          <QuestionPills
            questions={followups}
            disabled={streaming}
            label="Follow-up questions"
            onPick={(question) => void send(question)}
          />
        ) : null}
      </div>
      <form
        className="shrink-0 border-t border-line p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        {quote ? (
          <div className="mb-2 flex items-start justify-between gap-3 rounded-xl bg-room px-3 py-2 text-sm">
            <p className="line-clamp-3">
              <span className="font-medium text-clay">p. {quote.page}</span> {quote.text}
            </p>
            <button type="button" className="text-muted hover:text-ink" onClick={onQuoteUsed}>
              Remove
            </button>
          </div>
        ) : null}
        <div className="flex items-end gap-2">
          <label className="sr-only" htmlFor="ask">
            Ask this paper
          </label>
          <textarea
            id="ask"
            value={draft}
            rows={2}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
            placeholder="Ask about this paper"
            className="min-h-14 flex-1 resize-none rounded-xl border border-line bg-white/70 px-3 py-2 outline-none focus:border-pine"
          />
          {streaming ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              className="inline-flex min-h-11 shrink-0 items-center rounded-full border border-line px-4 py-2 text-sm"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              className="inline-flex min-h-11 shrink-0 items-center rounded-full bg-ink px-4 py-2 text-sm text-sheet"
            >
              Send
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

function AssistantTurn({
  message,
  streaming,
  isLastMessage,
  onJump,
  onContinue,
  pageCount,
}: {
  message: ChatMessage;
  streaming: boolean;
  isLastMessage: boolean;
  onJump: (page: number) => void;
  onContinue: () => void;
  pageCount?: number;
}) {
  const answerHost = useRef<HTMLDivElement>(null);
  const displayText = assistantDisplayText(message);
  const paused = isStepLimitPause(message);
  const showCopy = shouldShowAssistantCopy({
    role: message.role,
    content: displayText,
    streaming,
    isLastMessage,
  });

  return (
    <div className="space-y-2">
      {message.tool_trace.length ? (
        <div className="flex flex-wrap gap-2">
          {message.tool_trace.map((trace) => (
            <TraceBadge key={trace.id} trace={trace} />
          ))}
        </div>
      ) : null}
      {displayText ? (
        <div ref={answerHost}>
          <CitedText text={displayText} onJump={onJump} pageCount={pageCount} />
        </div>
      ) : streaming ? (
        <p className="text-sm text-muted">Reading…</p>
      ) : null}
      {paused && isLastMessage && !streaming ? (
        <button
          type="button"
          onClick={onContinue}
          className="rounded-full bg-ink px-3 py-1.5 text-sm text-sheet"
        >
          Continue
        </button>
      ) : null}
      {showCopy ? (
        <CopyResponseActions
          markdown={displayText}
          getAnswerElement={() => answerHost.current?.querySelector("[data-answer-root]") ?? null}
        />
      ) : null}
    </div>
  );
}

function TraceBadge({ trace }: { trace: ToolTrace }) {
  return (
    <details className="max-w-full rounded-full border border-line bg-white/60 px-2.5 py-1 text-xs text-muted open:rounded-xl open:px-3 open:py-2">
      <summary className="cursor-pointer list-none">
        <span className="font-medium text-ink">{labelFor(trace.tool)}</span>
        <span className="ml-2">{trace.status === "running" ? "…" : "done"}</span>
      </summary>
      <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-[11px] leading-4 text-muted">
        {JSON.stringify({ args: trace.args, result: trace.result ?? null }, null, 2)}
      </pre>
    </details>
  );
}
