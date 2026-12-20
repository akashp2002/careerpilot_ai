import { useEffect, useRef, useState } from "react";
import { chatJobSearch, followJobSearch, isLimitError, searchErrorMessage } from "../api/jobsApi";
import { useAuth } from "../context/AuthContext";
import CreateAccountButton from "./CreateAccountButton";
import type { ChatTurn, JobSearchResponse } from "../api/types";
import "./SearchChat.css";
import Logo from "./layout/Logo";

const MAX_MESSAGE_LENGTH = 600;

interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  text: string;
  tone?: "error";
  /** Live steps of a running search, shown under the assistant's message */
  steps?: string[];
  running?: boolean;
  /** When the search itself started, to show how long it has been going */
  startedAt?: number;
  /** A demo guest hit the demo's limit: offer an account */
  offerAccount?: boolean;
}

/** 75 -> "1:15" */
function elapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

interface SearchChatProps {
  skills: string[];
  onSessionStarted: (sessionId: string) => void;
  onComplete: (result: JobSearchResponse) => void;
}

function suggestionsFor(skills: string[]): string[] {
  const top = skills[0];
  return [
    "Jobs that fit my profile, in my city or remote",
    top ? `${top} roles in Bangalore or Pune, at least 8 LPA` : "Backend roles in Bangalore, at least 8 LPA",
    "Entry-level data analyst roles anywhere in India, no sales jobs",
  ];
}

/**
 * Conversational job search: the user describes what they want, the
 * assistant asks for anything missing, then plans and runs the search,
 * narrating each step as it happens.
 */
export default function SearchChat({ skills, onSessionStarted, onComplete }: SearchChatProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const { user } = useAuth();
  const nextId = useRef(1);
  const listRef = useRef<HTMLDivElement>(null);
  // Someone who went to another page finds the results in their searches:
  // don't pull them away when the search finishes
  const onPage = useRef(true);
  useEffect(() => {
    onPage.current = true;
    return () => {
      onPage.current = false;
    };
  }, []);

  // A clock for the "so far" under a running search
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [busy]);

  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages]);

  const add = (message: Omit<ChatMessage, "id">): number => {
    const id = nextId.current++;
    setMessages((current) => [...current, { ...message, id }]);
    return id;
  };

  const update = (id: number, change: (m: ChatMessage) => ChatMessage) => {
    setMessages((current) => current.map((m) => (m.id === id ? change(m) : m)));
  };

  const send = async (text: string) => {
    const message = text.trim();
    if (!message || busy) return;

    // The conversation so far, for context: what was asked and answered
    const history: ChatTurn[] = messages
      .filter((m) => m.tone !== "error")
      .map((m) => ({ role: m.role, content: m.text }));

    setDraft("");
    setBusy(true);
    add({ role: "user", text: message });
    const thinkingId = add({ role: "assistant", text: "Reading your request…", running: true });

    try {
      const answer = await chatJobSearch(message, history);
      if (answer.type === "clarify" || !answer.session_id) {
        update(thinkingId, (m) => ({ ...m, text: answer.reply, running: false }));
        setBusy(false);
        return;
      }

      onSessionStarted(answer.session_id);
      update(thinkingId, (m) => ({ ...m, text: answer.reply, steps: [], startedAt: Date.now() }));
      const result = await followJobSearch(answer.session_id, (progress) =>
        update(thinkingId, (m) => ({ ...m, steps: [...(m.steps ?? []), progress.message] }))
      );
      update(thinkingId, (m) => ({ ...m, running: false }));
      if (onPage.current) onComplete(result);
    } catch (error) {
      update(thinkingId, (m) => ({ ...m, running: false }));
      add({
        role: "assistant",
        tone: "error",
        text: searchErrorMessage(error, "Something went wrong with the search. Try again in a moment."),
        offerAccount: isLimitError(error) && Boolean(user?.guest),
      });
      setBusy(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void send(draft);
    }
  };

  return (
    <section className="search-chat" aria-label="Job search assistant">
      <div className="chat-header">
        <Logo size={30} />
        <div>
          <p className="chat-title">Search assistant</p>
          <p className="chat-subtitle">Plans the search, reads the most promising postings and ranks them against your resume</p>
        </div>
      </div>

      <div className="chat-log" ref={listRef} aria-live="polite">
        <div className="chat-message chat-message--assistant">
          <p>
            Tell me the role, where you'd like to work and anything that matters to you, like salary,
            remote work, skills a job must use or industries to avoid. I'll fill in the rest from your resume.
          </p>
        </div>

        {messages.map((m) => (
          <div
            key={m.id}
            className={`chat-message chat-message--${m.role} ${m.tone === "error" ? "chat-message--error" : ""}`}
          >
            <p>{m.text}</p>
            {m.steps && m.steps.length > 0 && (
              <ol className="chat-steps">
                {m.steps.map((step, i) => (
                  <li
                    key={i}
                    className={m.running && i === m.steps!.length - 1 ? "chat-step chat-step--active" : "chat-step"}
                  >
                    {step}
                  </li>
                ))}
              </ol>
            )}
            {m.running && m.startedAt && (
              <p className="chat-eta">
                Searches usually take under two minutes · {elapsed(now - m.startedAt)} so far
              </p>
            )}
            {m.offerAccount && (
              <div className="chat-account">
                <CreateAccountButton />
                <span>Free, and you can use your own resume.</span>
              </div>
            )}
            {m.running && (!m.steps || m.steps.length === 0) && <span className="chat-typing" aria-hidden="true" />}
          </div>
        ))}
      </div>

      {messages.length === 0 && (
        <div className="chat-suggestions">
          {suggestionsFor(skills).map((s) => (
            <button key={s} type="button" className="chat-suggestion" onClick={() => void send(s)}>
              {s}
            </button>
          ))}
        </div>
      )}

      <form
        className="chat-input-row"
        onSubmit={(e) => {
          e.preventDefault();
          void send(draft);
        }}
      >
        <textarea
          className="chat-input"
          rows={2}
          maxLength={MAX_MESSAGE_LENGTH}
          placeholder='e.g. "Backend roles in Bangalore or remote, at least 12 LPA, no sales roles"'
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={busy}
          aria-label="Describe the job you're looking for"
        />
        <button className="btn btn-primary chat-send" type="submit" disabled={busy || !draft.trim()}>
          {busy ? "Searching…" : "Send"}
        </button>
      </form>
    </section>
  );
}
