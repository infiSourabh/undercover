import { useCallback, useEffect, useState, type KeyboardEvent } from "react";
import { useLocation } from "react-router";
import { useSession } from "./useSession";
import {
  answerCopilotConfirmation,
  loadConversation,
  loadConversations,
  sendCopilotMessage,
  sidebarOpen,
  storeSidebarOpen,
  type Conversation,
  type ConversationSummary,
} from "./copilotApi";
import { CopilotThread } from "./CopilotThread";

function Composer({
  waiting,
  working,
  draft,
  setDraft,
  onSend,
}: Readonly<{
  waiting: boolean;
  working: boolean;
  draft: string;
  setDraft: (value: string) => void;
  onSend: () => void;
}>) {
  const locked = waiting || working;
  function onKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!locked) onSend();
    }
  }
  return (
    <label className="copilot-ask">
      Ask the Copilot
      <textarea
        value={draft}
        disabled={locked}
        placeholder={
          waiting ? "Answer the confirmation first" : "Ask the Copilot"
        }
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        onKeyDown={onKey}
      />
    </label>
  );
}

function ConversationList({
  items,
  currentId,
  onOpen,
  onNew,
}: Readonly<{
  items: ConversationSummary[];
  currentId: string | null;
  onOpen: (id: string) => void;
  onNew: () => void;
}>) {
  return (
    <div className="copilot-top">
      <button type="button" className="secondary" onClick={onNew}>
        New conversation
      </button>
      <ul className="copilot-history">
        {items.map((row) => (
          <li key={row.conversation_id}>
            <button
              type="button"
              className={
                row.conversation_id === currentId
                  ? "copilot-history-item is-current"
                  : "copilot-history-item"
              }
              onClick={() => {
                onOpen(row.conversation_id);
              }}
            >
              {row.title}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Copilot() {
  const location = useLocation();
  const session = useSession();
  const [open, setOpen] = useState(sidebarOpen);
  const [list, setList] = useState<ConversationSummary[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [draft, setDraft] = useState("");
  const [notice, setNotice] = useState("");

  const refreshList = useCallback(() => {
    void loadConversations()
      .then(setList)
      .catch(() => {
        setList([]);
      });
  }, []);

  const refreshOne = useCallback((id: string) => {
    void loadConversation(id).then(setConversation);
  }, []);

  useEffect(() => {
    if (session && location.pathname !== "/sign-in") refreshList();
  }, [location.pathname, refreshList, session]);

  useEffect(() => {
    if (conversationId) refreshOne(conversationId);
  }, [conversationId, refreshOne]);

  const working = conversation?.turn?.status === "working";
  useEffect(() => {
    if (!working || !conversationId) return;
    let ignore = false;
    let inflight = false;
    const tick = () => {
      if (inflight) return;
      inflight = true;
      void loadConversation(conversationId)
        .then((next) => {
          if (!ignore) setConversation(next);
        })
        .finally(() => {
          inflight = false;
        });
    };
    const timer = window.setInterval(tick, 1000);
    return () => {
      ignore = true;
      window.clearInterval(timer);
    };
  }, [conversationId, working]);

  if (location.pathname === "/sign-in" || !session) return null;

  function chooseOpen(next: boolean) {
    storeSidebarOpen(next);
    setOpen(next);
  }

  function startNew() {
    setConversationId(null);
    setConversation(null);
    setDraft("");
    setNotice("");
  }

  async function postMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed) return;
    setDraft("");
    setNotice("");
    const saved = await sendCopilotMessage(conversationId, trimmed);
    if (!saved) {
      setNotice("Please sign in again.");
      return;
    }
    setConversation(saved);
    setConversationId(saved.conversation_id);
    refreshList();
  }

  async function postAnswer(accepted: boolean) {
    if (!conversationId) return;
    const saved = await answerCopilotConfirmation(conversationId, accepted);
    if (!saved) {
      setNotice("Please sign in again.");
      return;
    }
    setConversation(saved);
    refreshList();
  }

  if (!open) {
    return (
      <aside className="copilot is-collapsed" aria-label="Copilot">
        <button
          type="button"
          className="copilot-toggle"
          onClick={() => {
            chooseOpen(true);
          }}
        >
          Open Copilot
        </button>
      </aside>
    );
  }

  const waiting = conversation?.turn?.status === "waiting_for_confirmation";
  return (
    <aside className="copilot" aria-label="Copilot">
      <header className="copilot-header">
        <h2>Copilot</h2>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            chooseOpen(false);
          }}
        >
          Collapse Copilot
        </button>
      </header>
      <ConversationList
        items={list}
        currentId={conversationId}
        onOpen={setConversationId}
        onNew={startNew}
      />
      <CopilotThread
        conversation={conversation}
        name={session.name}
        onSuggest={(text) => {
          void postMessage(text);
        }}
        onAnswer={(accepted) => {
          void postAnswer(accepted);
        }}
      />
      <footer className="copilot-composer">
        {notice ? <p className="copilot-notice">{notice}</p> : null}
        <Composer
          waiting={waiting}
          working={working}
          draft={draft}
          setDraft={setDraft}
          onSend={() => {
            void postMessage(draft);
          }}
        />
        <p className="copilot-who">Signed in as {session.name}</p>
      </footer>
    </aside>
  );
}
