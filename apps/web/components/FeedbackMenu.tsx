"use client";

import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import { useSession } from "@/components/SessionProvider";
import {
  githubNewIssueUrl,
  SECURITY_POLICY_URL,
  type IssueTemplateKind,
} from "@/lib/github-issues";

const CHOICES: { kind: IssueTemplateKind; label: string; hint: string }[] = [
  { kind: "bug", label: "Report a bug", hint: "Something is broken" },
  { kind: "feature", label: "Request a feature", hint: "Suggest an improvement" },
  { kind: "question", label: "Ask a question", hint: "Setup, docs, or how-to" },
];

const LINK_CLASS =
  "flex min-h-11 w-full flex-col items-start justify-center rounded-lg px-3 py-2 text-left text-sm text-ink hover:bg-room focus-visible:bg-room focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine";

export function FeedbackMenu() {
  const session = useSession();
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const panelId = useId();
  const [panelStyle, setPanelStyle] = useState<CSSProperties>({});

  useEffect(() => {
    const node = detailsRef.current;
    if (!node) return;

    function close() {
      if (!detailsRef.current?.open) return;
      detailsRef.current.open = false;
    }

    function place() {
      const details = detailsRef.current;
      const summary = details?.querySelector("summary");
      if (!details?.open || !summary) {
        setPanelStyle({});
        return;
      }
      if (window.innerWidth >= 640) {
        setPanelStyle({});
        return;
      }
      const header = details.closest("header");
      const bottom = (header ?? summary).getBoundingClientRect().bottom;
      setPanelStyle({
        position: "fixed",
        left: 12,
        right: 12,
        top: Math.round(bottom + 8),
        width: "auto",
        marginTop: 0,
      });
    }

    function onKey(event: KeyboardEvent) {
      if (event.key !== "Escape" || !detailsRef.current?.open) return;
      event.preventDefault();
      close();
      detailsRef.current?.querySelector("summary")?.focus();
    }

    function onPointer(event: PointerEvent) {
      const details = detailsRef.current;
      if (!details?.open) return;
      if (event.target instanceof Node && !details.contains(event.target)) close();
    }

    node.addEventListener("toggle", place);
    window.addEventListener("resize", place);
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      node.removeEventListener("toggle", place);
      window.removeEventListener("resize", place);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, []);

  return (
    <details ref={detailsRef} className="relative">
      <summary
        className="inline-flex min-h-11 cursor-pointer list-none items-center justify-center rounded-full px-1.5 text-xs text-muted hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:px-2 sm:text-sm [&::-webkit-details-marker]:hidden"
        aria-controls={panelId}
      >
        Feedback
      </summary>
      <div
        id={panelId}
        style={panelStyle}
        className="absolute right-0 z-50 mt-2 w-72 max-w-[calc(100vw-1.5rem)] rounded-2xl border border-line bg-sheet p-2 text-left shadow-sheet"
      >
        <p className="px-3 pb-2 pt-1 text-xs leading-5 text-muted">
          Opens GitHub in a new tab. Sign in there if asked. Do not paste API keys.
        </p>
        <ul className="m-0 list-none p-0">
          {CHOICES.map((choice) => (
            <li key={choice.kind}>
              <a
                href={githubNewIssueUrl({ kind: choice.kind, storage: session.storage })}
                target="_blank"
                rel="noopener noreferrer"
                className={LINK_CLASS}
              >
                <span className="block font-medium">{choice.label}</span>
                <span className="block text-xs text-muted">{choice.hint}</span>
              </a>
            </li>
          ))}
          <li className="mt-1 border-t border-line pt-1">
            <a
              href={SECURITY_POLICY_URL}
              target="_blank"
              rel="noopener noreferrer"
              className={LINK_CLASS}
            >
              <span className="block font-medium">Security report</span>
              <span className="block text-xs text-muted">Private disclosure, not a public issue</span>
            </a>
          </li>
        </ul>
      </div>
    </details>
  );
}
