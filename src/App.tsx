import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  ArrowRight,
  Bookmark,
  ArrowUp,
  ArrowUpRight,
  Trash2,
  Paperclip,
  UserRound,
  Copy,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Clock3,
  CloudUpload,
  Database,
  FileCheck2,
  FileText,
  FolderOpen,
  Grid2X2,
  LayoutDashboard,
  List,
  LoaderCircle,
  MessageSquareText,
  Plus,
  RefreshCw,
  Search,
  Server,
  Settings,
  Sparkles,
  Upload,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import {
  API_BASE_URL,
  research,
  getDocuments,
  getErrorMessage,
  getHealth,
  getVersions,
  uploadDocument,
  type ResearchAnswer,
} from "./api/client";
import { Citations, Feedback, PagePreview, ScopePicker } from "./components/ResearchTools";
import type {
  ConnectionState,
  DocumentRecord,
  SourceReference,
  UploadProgress,
  UploadResponse,
} from "./api/types";
import { Cover, cleanTitle } from "./components/Cover";
import { sampleDocs, sampleLibrary, sampleAnswer } from "./sample";
import { Brand } from "./components/Brand";
import { SignIn } from "./components/SignIn";
import {
  ApiError,
  getTrash,
  MissingUpload,
  resumeIndex,
  setSession,
  setTrashed,
  setWorkspaceClosed,
  verifyAccount,
} from "./api/client";

type Account = Awaited<ReturnType<typeof verifyAccount>>;

type Page = "overview" | "research" | "documents" | "activity" | "settings";
type ViewMode = "grid" | "list";

interface ChatMessage {
  id: number;
  question: string;
  response?: ResearchAnswer;
  progress?: string;
  error?: string;
  expired?: boolean;
}

const navItems: { id: Page; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "research", label: "AI Research", icon: MessageSquareText },
  { id: "documents", label: "Documents", icon: FolderOpen },
  { id: "activity", label: "Activity", icon: Activity },
  { id: "settings", label: "Settings", icon: Settings },
];

type Draft = { text: string; ids: number[]; send?: boolean };

function App() {
  const [demo, setDemo] = useState(false);
  const [account, setAccount] = useState<Account>();
  const signOut = useCallback(() => {
    setSession();
    setAccount(undefined);
  }, []);
  useEffect(() => {
    if (!account) return;
    const timer = window.setTimeout(signOut, Math.max(0, account.expires * 1000 - Date.now()));
    return () => window.clearTimeout(timer);
  }, [account, signOut]);
  if (demo)
    return (
      <Workspace
        demo
        account={{ sub: "sample", email: null, expires: 0 }}
        signOut={() => setDemo(false)}
      />
    );
  if (!account)
    return (
      <SignIn
        onSample={() => setDemo(true)}
        onSuccess={(token, user) => {
          setSession({ token, end: signOut });
          setAccount(user);
        }}
      />
    );
  return <Workspace key={account.sub} account={account} signOut={signOut} />;
}

function Workspace({
  account,
  signOut,
  demo = false,
}: {
  demo?: boolean;
  account: Account;
  signOut: () => void;
}) {
  const [closed, setClosed] = useState(false);
  const [changing, setChanging] = useState(false);
  const [workspaceError, setWorkspaceError] = useState("");
  const draft = useRef<Draft>({ text: "", ids: [] });
  const [page, setPage] = useState<Page>("documents");
  const [menu, setMenu] = useState(false);
  const [libraryAction, setLibraryAction] = useState<"search" | "upload" | null>(null);
  const [saved, setSaved] = useState<number[]>([]);
  const [scopePicker, setScopePicker] = useState(false);
  const [libraryIds, setLibraryIds] = useState<number[]>([]);
  const profile = useRef<HTMLDivElement>(null);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") setMenu(false);
      if (
        !closed &&
        (e.ctrlKey || e.metaKey) &&
        e.key.toLowerCase() === "k" &&
        !document.querySelector("dialog[open]")
      ) {
        e.preventDefault();
        setMenu(false);
        setPage("documents");
        setLibraryAction("search");
        window.scrollTo(0, 0);
      }
    }
    function outside(e: PointerEvent) {
      if (!profile.current?.contains(e.target as Node)) setMenu(false);
    }
    window.addEventListener("keydown", key);
    window.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", key);
      window.removeEventListener("pointerdown", outside);
    };
  }, [closed]);
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(true);
  const [documentsError, setDocumentsError] = useState("");

  const loadData = useCallback(async () => {
    if (demo) {
      setDocuments(sampleDocs);
      setDocumentsLoading(false);
      return;
    }
    setConnection("checking");
    setDocumentsLoading(true);
    const healthResult = getHealth()
      .then(() => setConnection("connected"))
      .catch(() => setConnection("disconnected"));
    const documentsResult = getDocuments()
      .then((result) => {
        setDocuments(result.documents);
        setDocumentsError("");
      })
      .catch((error) => {
        if (error instanceof ApiError && error.status === 423) {
          setDocuments([]);
          setClosed(true);
        } else setDocumentsError(getErrorMessage(error));
      })
      .finally(() => setDocumentsLoading(false));
    await Promise.allSettled([healthResult, documentsResult]);
  }, [demo]);

  useEffect(() => {
    void loadData();
    const reconnect = () => void loadData();
    const disconnect = () => setConnection("disconnected");
    window.addEventListener("online", reconnect);
    window.addEventListener("offline", disconnect);
    return () => {
      window.removeEventListener("online", reconnect);
      window.removeEventListener("offline", disconnect);
    };
  }, [loadData]);

  async function changeWorkspace(next: boolean) {
    if (
      next &&
      !window.confirm(
        "Close this workspace? All documents and versions will be kept. Sign in with the same Google account to restore access.",
      )
    )
      return;
    setChanging(true);
    setWorkspaceError("");
    try {
      await setWorkspaceClosed(next);
      draft.current = { text: "", ids: [] };
      setDocuments([]);
      setClosed(next);
      setLibraryIds([]);
      setSaved([]);
      setPage("documents");
      if (!next) await loadData();
    } catch (error) {
      setWorkspaceError(getErrorMessage(error));
    } finally {
      setChanging(false);
    }
  }

  if (closed)
    return (
      <main className="signin">
        <section>
          <Brand />
          <h1>Workspace closed</h1>
          <p>Your library is hidden. Restoring access keeps items in Trash where they were.</p>
          <button
            className="button primary"
            disabled={changing}
            onClick={() => void changeWorkspace(false)}
          >
            Restore workspace
          </button>
          <button className="button secondary" onClick={signOut}>
            Sign out
          </button>
          {workspaceError && <p role="alert">{workspaceError}</p>}
        </section>
      </main>
    );

  function navigate(next: Page) {
    setPage(next);
    setMenu(false);
    setLibraryAction(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  return (
    <div className="app-shell">
      <div className="workspace">
        <header className="topbar">
          <button aria-label="Index home" onClick={() => navigate("documents")}>
            <Brand />
          </button>
          <nav aria-label="Workspace" className="primary-nav">
            <button
              aria-label="Documents"
              aria-current={page === "documents" ? "page" : undefined}
              onClick={() => navigate("documents")}
            >
              Library
            </button>
            <button
              aria-label="AI Research"
              aria-current={page === "research" ? "page" : undefined}
              onClick={() => navigate("research")}
            >
              Research
            </button>
          </nav>
          <div className="account-actions">
            <button
              className="header-search"
              aria-label="Search library"
              aria-keyshortcuts="Control+k Meta+k"
              onClick={() => {
                navigate("documents");
                setLibraryAction("search");
              }}
            >
              <Search size={18} />
              <span>Search</span>
              <kbd>Ctrl K</kbd>
            </button>
            {demo ? (
              <button className="button primary small" onClick={signOut}>
                Exit sample
              </button>
            ) : (
              <button
                className="button primary small"
                aria-label="Upload PDF"
                onClick={() => {
                  navigate("documents");
                  setLibraryAction("upload");
                }}
              >
                <Plus size={17} />
                <span>Upload PDF</span>
              </button>
            )}
            {!demo && (
              <div ref={profile} className="relative">
                <button
                  className="profile"
                  aria-label="Account menu"
                  aria-expanded={menu}
                  onClick={() => setMenu(!menu)}
                >
                  {account.email?.slice(0, 2).toUpperCase() || <UserRound size={17} />}
                </button>
                {menu && (
                  <div className="profile-panel">
                    <ConnectionBadge state={connection} />
                    {navItems.map(({ id, icon: Icon, label }) => (
                      <button key={id} onClick={() => navigate(id)}>
                        <Icon size={16} />
                        {label}
                      </button>
                    ))}
                    <button onClick={signOut}>Sign out</button>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>
        <main>
          {page === "overview" && (
            <OverviewPage
              documents={documents}
              loading={documentsLoading}
              error={documentsError}
              connection={connection}
              onNavigate={navigate}
              onRefresh={loadData}
            />
          )}
          {page === "research" && (
            <ResearchPage documents={documents} draft={draft.current} demo={demo} />
          )}
          {page === "documents" && (
            <DocumentsPage
              demo={demo}
              action={libraryAction}
              setAction={setLibraryAction}
              saved={saved}
              toggle={(id) =>
                setSaved((old) => (old.includes(id) ? old.filter((n) => n !== id) : [...old, id]))
              }
              ask={(ids, text = "") => {
                draft.current = { ids, text, send: !!text };
                navigate("research");
              }}
              ids={libraryIds}
              pick={() => setScopePicker(true)}
              controls={!!account.workspace_controls}
              documents={documents}
              loading={documentsLoading}
              error={documentsError}
              onRefresh={loadData}
            />
          )}
          {page === "activity" && (
            <ActivityPage
              documents={documents}
              connection={connection}
              loading={documentsLoading}
            />
          )}
          {page === "settings" && (
            <SettingsPage
              account={account}
              connection={connection}
              onRefresh={loadData}
              close={account.workspace_controls ? () => void changeWorkspace(true) : undefined}
              changing={changing}
              error={workspaceError}
            />
          )}
          {scopePicker && (
            <ScopePicker
              docs={documents}
              ids={libraryIds}
              apply={(ids) => {
                setLibraryIds(ids);
                setScopePicker(false);
              }}
              close={() => setScopePicker(false)}
            />
          )}
        </main>
      </div>
    </div>
  );
}

function ConnectionBadge({ state }: { state: ConnectionState }) {
  const Icon = state === "connected" ? Wifi : state === "checking" ? LoaderCircle : WifiOff;
  return (
    <div className={`connection-badge ${state}`}>
      <Icon size={14} className={state === "checking" ? "spin" : ""} />
      <span>
        {state === "connected"
          ? "Backend connected"
          : state === "checking"
            ? "Checking connection"
            : "Backend offline"}
      </span>
    </div>
  );
}

function OverviewPage({
  documents,
  loading,
  error,
  connection,
  onNavigate,
  onRefresh,
}: {
  documents: DocumentRecord[];
  loading: boolean;
  error: string;
  connection: ConnectionState;
  onNavigate: (page: Page) => void;
  onRefresh: () => void;
}) {
  const chunks = documents.reduce((total, document) => total + document.chunks, 0);
  const maxChunks = Math.max(...documents.map((document) => document.chunks), 1);

  return (
    <div className="page page-overview">
      <section className="overview-hero">
        <div className="hero-copy">
          <span className="section-kicker">
            <Sparkles size={15} /> DOCUMENT INTELLIGENCE
          </span>
          <h2>
            Your knowledge,
            <br />
            <em>intelligently connected.</em>
          </h2>
          <p>Explore your documents and discover precise, source-grounded insights with AI.</p>
          <div className="hero-actions">
            <button className="button primary" onClick={() => onNavigate("research")}>
              Start researching <ArrowRight size={17} />
            </button>
            <button className="button secondary" onClick={() => onNavigate("documents")}>
              <Upload size={17} /> Upload document
            </button>
          </div>
        </div>
        <div className="overview-art">
          <Cover name="Earth Systems" />
        </div>
      </section>

      <section className="metrics-strip" aria-label="Workspace statistics">
        <div className="metric">
          <span className="metric-icon">
            <FileCheck2 size={19} />
          </span>
          <div>
            <strong>{loading ? "—" : documents.length}</strong>
            <span>Indexed documents</span>
          </div>
        </div>
        <div className="metric">
          <span className="metric-icon">
            <Database size={19} />
          </span>
          <div>
            <strong>{loading ? "—" : chunks.toLocaleString()}</strong>
            <span>Searchable chunks</span>
          </div>
        </div>
        <div className="metric">
          <span className="metric-icon">
            <Server size={19} />
          </span>
          <div>
            <strong className={`status-text ${connection}`}>
              {connection === "connected"
                ? "Online"
                : connection === "checking"
                  ? "Checking"
                  : "Offline"}
            </strong>
            <span>Backend status</span>
          </div>
        </div>
      </section>

      {error && <InlineError message={error} onRetry={onRefresh} />}

      <section className="overview-lower">
        <div className="documents-preview">
          <div className="section-heading">
            <div>
              <span className="eyebrow">YOUR KNOWLEDGE BASE</span>
              <h3>Indexed documents</h3>
            </div>
            <button className="text-button" onClick={() => onNavigate("documents")}>
              View library <ChevronRight size={16} />
            </button>
          </div>
          {loading ? (
            <DocumentSkeleton rows={3} />
          ) : documents.length ? (
            <div className="document-bars">
              {documents.slice(0, 5).map((document) => (
                <div className="document-bar-row" key={document.document_id}>
                  <div className="document-title">
                    <span className="file-icon">
                      <FileText size={17} />
                    </span>
                    <span title={document.filename}>{document.filename}</span>
                  </div>
                  <div className="chunk-bar">
                    <span
                      style={{ width: `${Math.max(8, (document.chunks / maxChunks) * 100)}%` }}
                    />
                  </div>
                  <strong>{document.chunks}</strong>
                  <span className="row-unit">chunks</span>
                </div>
              ))}
            </div>
          ) : (
            <EmptyDocuments onUpload={() => onNavigate("documents")} />
          )}
        </div>

        <div className="research-promo">
          <div>
            <span className="eyebrow">AI RESEARCH</span>
            <h3>Turn documents into decisions.</h3>
            <p>Ask complex questions and get clear answers connected to their original sources.</p>
          </div>
          <button onClick={() => onNavigate("research")} aria-label="Open AI Research">
            <ArrowRight size={20} />
          </button>
        </div>
      </section>
    </div>
  );
}

function CopyAnswer({ response }: { response: ResearchAnswer }) {
  const [label, setLabel] = useState("Copy with sources");
  async function copy() {
    const references = response.sources.map(
      (s) => `${s.filename} · #${s.document_id} · v${s.version} · p. ${s.page ?? "—"}`,
    );
    try {
      await navigator.clipboard.writeText([response.answer, ...references].join("\n"));
      setLabel("Copied");
    } catch {
      setLabel("Copy blocked. Select the answer manually.");
    }
  }
  return (
    <button className="copy" aria-label={label} title={label} aria-live="polite" onClick={copy}>
      <Copy size={16} />
      {label !== "Copy with sources" && label}
    </button>
  );
}

function ResearchPage({
  documents,
  draft,
  demo,
}: {
  demo: boolean;
  documents: DocumentRecord[];
  draft: Draft;
}) {
  const [scope, setScope] = useState<number[]>(draft.ids);
  const [picking, setPicking] = useState(false);
  const [preview, setPreview] = useState<SourceReference>();
  const inFlight = useRef<AbortController | null>(null);
  useEffect(() => () => inFlight.current?.abort(), []);
  const [question, setQuestion] = useState(draft.text);
  const [online, setOnline] = useState(navigator.onLine);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!draft.send) return;
    // Cancel the first scheduled submit during React's development remount.
    const timer = window.setTimeout(() => {
      draft.send = false;
      void submit(draft.text);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [draft]);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!loading) {
      draft.text = question;
      draft.ids = scope;
    }
  }, [draft, loading, question, scope]);

  function reset() {
    setMessages([]);
    setQuestion("");
    setPreview(undefined);
  }

  async function submit(rawQuestion: string) {
    const cleanQuestion = rawQuestion.trim();
    if ((!online && !demo) || !cleanQuestion || loading || inFlight.current) return;
    draft.text = cleanQuestion;
    draft.ids = scope;
    const controller = new AbortController();
    inFlight.current = controller;
    const id = Date.now();
    setQuestion("");
    setPreview(undefined);
    setLoading(true);
    setMessages((current) => [...current, { id, question: cleanQuestion }]);
    try {
      if (scope.some((id) => !documents.some((d) => d.document_id === id)))
        throw new Error(
          "A selected document is unavailable. Review your selection before sending.",
        );
      const previous = [...messages].reverse().find((m) => m.response)?.response?.answer_id;
      const response = demo
        ? sampleAnswer(cleanQuestion, scope)
        : await research(
            cleanQuestion,
            scope,
            previous,
            (progress) => {
              setMessages((current) => current.map((m) => (m.id === id ? { ...m, progress } : m)));
              endRef.current?.scrollIntoView({ block: "nearest" });
            },
            AbortSignal.any([controller.signal, AbortSignal.timeout(120_000)]),
          );
      if (controller.signal.aborted) throw new Error("Stopped");
      draft.text = "";
      setMessages((current) =>
        current.map((message) => (message.id === id ? { ...message, response } : message)),
      );
      if (demo && window.innerWidth > 800)
        setPreview(response.sources[response.sources.length - 1]);
    } catch (error) {
      const expired = error instanceof ApiError && [404, 409].includes(error.status || 0);
      const detail = controller.signal.aborted
        ? "Stopped. Your question is ready to edit."
        : getErrorMessage(error);
      setQuestion(cleanQuestion);
      setMessages((current) =>
        current.map((m) => (m.id === id ? { ...m, error: detail, expired } : m)),
      );
    } finally {
      inFlight.current = null;
      setLoading(false);
      setTimeout(() => endRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
    }
  }

  const activeSources =
    messages.find((m) => preview && m.response?.sources.includes(preview))?.response?.sources || [];
  const scopeLabel =
    scope.length === 1
      ? documents.find((d) => d.document_id === scope[0])?.filename || "Review selection"
      : scope.length
        ? `${scope.length} selected`
        : `All documents (${documents.length})`;

  return (
    <div className={"research-layout " + (preview ? "reading" : "")}>
      {picking && (
        <ScopePicker
          docs={documents}
          ids={scope}
          close={() => setPicking(false)}
          apply={(ids) => {
            if (ids.length !== scope.length || ids.some((id) => !scope.includes(id))) {
              reset();
              setQuestion(question);
              setScope(ids);
            }
            setPicking(false);
          }}
        />
      )}
      <section className="conversation">
        <div className="conversation-context">
          <strong title={scopeLabel}>
            {scope.length === 1 ? cleanTitle(scopeLabel) : "Research"}
          </strong>
          <span>{demo ? "Sample · local search" : "Last two answered turns · 30 min"}</span>
          <button className="new-chat" disabled={loading} onClick={reset}>
            <Plus size={16} /> New chat
          </button>
        </div>
        <div className={`message-canvas ${messages.length ? "has-messages" : ""}`}>
          {!messages.length ? (
            <div className="research-empty">
              <span className="star">✦</span>
              <h2>Ask your library.</h2>
              <p>
                {demo
                  ? "Explore the sample passages with keyword search. No AI calls."
                  : "Choose your sources below or search every indexed document."}
              </p>
              <div className="suggestions">
                {(demo
                  ? (scope.length ? scope : [1, 2, 3])
                      .slice(0, 3)
                      .map((id) => sampleLibrary[id - 1][2])
                  : [
                      "Summarize the key ideas across my documents",
                      "What topics appear most frequently?",
                      "Compare the main conclusions in my sources",
                    ]
                ).map((suggestion) => (
                  <button
                    key={suggestion}
                    onClick={() => {
                      setQuestion(suggestion);
                      input.current?.focus();
                    }}
                  >
                    <span>{suggestion}</span>
                    <ArrowRight size={15} />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="messages">
              {messages.map((message) => (
                <article className="message-pair" key={message.id}>
                  <div className="user-question">
                    <p>{message.question}</p>
                  </div>
                  <div className="ai-answer">
                    <div className="answer-body">
                      <div className="answer-label">
                        <span className="star">✦</span>index
                      </div>
                      {!message.response &&
                        !message.error &&
                        (message.progress ? (
                          <p className="draft-answer" role="status">
                            {message.progress}
                          </p>
                        ) : (
                          <ThinkingState />
                        ))}
                      {message.error && (
                        <div role="alert" className="answer-error flex-wrap">
                          <CircleAlert size={17} />
                          <span>{message.error}</span>
                          {message.expired && (
                            <button
                              className="text-button"
                              disabled={loading}
                              onClick={() => {
                                setMessages([]);
                                setPreview(undefined);
                                setQuestion(question || message.question);
                                input.current?.focus();
                              }}
                            >
                              Start fresh with question
                            </button>
                          )}
                        </div>
                      )}
                      {message.response && (
                        <>
                          <MarkdownText
                            text={message.response.answer}
                            sources={message.response.sources}
                            open={setPreview}
                          />
                          <Citations sources={message.response.sources} open={setPreview} />
                          <div className="flex items-center gap-4 mt-4">
                            <CopyAnswer response={message.response} />
                            {!demo && <Feedback id={message.response.answer_id} />}
                          </div>
                          {message.response.sources.length === 0 && (
                            <p className="no-sources">
                              No source references were returned for this answer.
                            </p>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                </article>
              ))}
              <div ref={endRef} />
            </div>
          )}
        </div>

        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault();
            void submit(question);
          }}
        >
          <textarea
            ref={input}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                void submit(question);
              }
            }}
            placeholder={messages.length ? "Ask a follow-up…" : "Ask a question…"}
            maxLength={2000}
            rows={2}
            disabled={loading}
            aria-label="Research question"
          />
          <div className="composer-footer">
            <button
              type="button"
              className="scope-trigger"
              disabled={loading}
              onClick={() => setPicking(true)}
            >
              <Paperclip size={16} />
              <span>{scopeLabel} ▾</span>
            </button>
            {!online && !demo && <span role="status">Offline · Reconnect to send</span>}
            {loading ? (
              <button
                type="button"
                aria-label="Stop answer"
                onClick={() => inFlight.current?.abort()}
              >
                ■
              </button>
            ) : (
              <button
                type="submit"
                disabled={(!demo && !online) || !question.trim()}
                aria-label="Send question"
              >
                <ArrowUp size={18} />
              </button>
            )}
          </div>
        </form>
      </section>

      {preview && (
        <PagePreview
          key={preview.document_id + "-" + preview.version + "-" + preview.page}
          demo={demo}
          source={preview}
          sources={activeSources}
          select={setPreview}
          close={() => setPreview(undefined)}
        />
      )}
    </div>
  );
}

function MarkdownText({
  text,
  sources,
  open,
}: {
  text: string;
  sources: SourceReference[];
  open: (s: SourceReference) => void;
}) {
  function inlineMarkdown(line: string) {
    return line.split(/(\[Source: .*?, Page: \d+\])/g).map((part, index) => {
      const matches = sources.filter(
        (s) => part === "[Source: " + s.filename + ", Page: " + s.page + "]",
      );
      // Identical labels can refer to distinct documents. Keep their ID-specific buttons below.
      if (matches.length === 1) {
        const source = matches[0];
        return (
          <button
            key={index}
            className="inline-source"
            aria-label={source.filename + ", p. " + source.page}
            title={source.filename + ", p. " + source.page}
            onClick={() => open(source)}
          >
            [{sources.indexOf(source) + 1}]
          </button>
        );
      }
      return <span key={index}>{inlineFormatting(part)}</span>;
    });
  }
  const lines = text.split("\n");
  const nodes: ReactNode[] = [];
  let list: string[] = [];
  const flushList = () => {
    if (!list.length) return;
    nodes.push(
      <ul key={`list-${nodes.length}`}>
        {list.map((item, index) => (
          <li key={index}>{inlineMarkdown(item)}</li>
        ))}
      </ul>,
    );
    list = [];
  };
  lines.forEach((line, index) => {
    if (/^[-*]\s+/.test(line)) {
      list.push(line.replace(/^[-*]\s+/, ""));
      return;
    }
    flushList();
    if (!line.trim()) return;
    if (/^#{1,3}\s/.test(line)) {
      nodes.push(<h4 key={index}>{inlineMarkdown(line.replace(/^#{1,3}\s/, ""))}</h4>);
    } else {
      nodes.push(<p key={index}>{inlineMarkdown(line)}</p>);
    }
  });
  flushList();
  return <div className="markdown-answer">{nodes}</div>;
}

function inlineFormatting(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**"))
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`"))
      return <code key={index}>{part.slice(1, -1)}</code>;
    return part;
  });
}

function ThinkingState() {
  return (
    <div className="thinking">
      <span />
      <span />
      <span />
      <p>Searching your knowledge base</p>
    </div>
  );
}

function category(doc: DocumentRecord, demo: boolean) {
  if (demo) return sampleLibrary[doc.document_id - 1][1];
  if (/note|minutes|lecture|memo/i.test(doc.filename)) return "Notes";
  if (/report|annual|financial|review/i.test(doc.filename)) return "Reports";
  if (/book|manual|guide|handbook/i.test(doc.filename)) return "Books";
  return "Papers";
}

function DocumentsPage({
  demo,
  action,
  setAction,
  saved,
  toggle,
  ask,
  ids,
  pick,
  controls,
  documents,
  loading,
  error,
  onRefresh,
}: {
  demo: boolean;
  action: "search" | "upload" | null;
  setAction: (value: "search" | "upload" | null) => void;
  saved: number[];
  toggle: (id: number) => void;
  ask: (ids: number[], text?: string) => void;
  ids: number[];
  pick: () => void;
  controls: boolean;
  documents: DocumentRecord[];
  loading: boolean;
  error: string;
  onRefresh: () => void;
}) {
  const [search, setSearch] = useState("");
  const [trash, setTrash] = useState<DocumentRecord[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [trashError, setTrashError] = useState("");

  async function updateTrash(record?: DocumentRecord, move = false) {
    if (
      record &&
      move &&
      !window.confirm(
        `Move “${record.filename}” and all versions to Trash? You can restore them later.`,
      )
    )
      return;
    setBusy(true);
    setTrashError("");
    try {
      if (record) {
        await setTrashed(record, move);
        onRefresh();
      }
      if (trash || !record) setTrash((await getTrash()).documents);
    } catch (err) {
      setTrashError(getErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  const [view, setView] = useState<ViewMode>("grid");
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [stage, setStage] = useState("");
  const [retryJob, setRetryJob] = useState("");
  const retryPicker = useRef<HTMLInputElement>(null);
  const [uploadResult, setUploadResult] = useState<{
    type: "stored" | "skipped" | "error";
    message: string;
  } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const [tab, setTab] = useState("All");
  const [sort, setSort] = useState("Newest");
  const [query, setQuery] = useState("");
  const searchBox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (action === "search") searchBox.current?.focus();
  }, [action]);
  const filtered = useMemo(() => {
    const list = documents.filter(
      (doc) =>
        (tab === "Saved"
          ? saved.includes(doc.document_id)
          : tab === "All" || category(doc, demo) === tab) &&
        (action !== "search" || doc.filename.toLowerCase().includes(search.trim().toLowerCase())),
    );
    if (sort === "A–Z") list.sort((a, b) => a.filename.localeCompare(b.filename));
    if (sort === "Oldest") list.reverse();
    return list;
  }, [documents, sort, action, search, tab, saved, demo]);
  const showUpload =
    !demo && (action === "upload" || uploading || (!documents.length && !loading && !error));

  async function checkPending() {
    if (uploading) return;
    setUploading(true);
    setRetryJob("");
    setStage("Checking pending indexing");
    setUploadResult(null);
    try {
      const result = await resumeIndex(setStage);
      setUploadResult(
        result
          ? { type: "stored", message: result.message || "Indexing finished." }
          : {
              type: "skipped",
              message: "No pending uploads. Check your refreshed library before uploading again.",
            },
      );
    } catch (error) {
      if (error instanceof MissingUpload) setRetryJob(error.job);
      setUploadResult({ type: "error", message: getErrorMessage(error) });
    } finally {
      setUploading(false);
      onRefresh();
    }
  }

  async function handleFile(file?: File, target?: DocumentRecord, retry?: string) {
    if (!file || uploading) return;
    if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      setUploadResult({
        type: "error",
        message: "Choose a PDF file to add to your knowledge base.",
      });
      return;
    }
    if (
      target &&
      !window.confirm(
        `Use “${file.name}” as version ${target.version + 1} of “${target.filename}” (#${target.document_id})? Previous versions will be kept, but only the new version will be searchable. Use non-sensitive files. Extracted text is stored and matching passages are sent to Groq when you ask a question.`,
      )
    )
      return;
    setUploading(true);
    setStage("Uploading PDF");
    setProgress({ loaded: 0, total: file.size, percent: 0 });
    setUploadResult(null);
    try {
      const result: UploadResponse = await uploadDocument(
        file,
        setProgress,
        target,
        setStage,
        retry,
      );
      setRetryJob("");
      const status = String(result.status || "").toLowerCase();
      const skipped = status === "skipped" || /already|duplicate|exist/i.test(result.message || "");
      setUploadResult({
        type: skipped ? "skipped" : "stored",
        message:
          result.message ||
          (skipped
            ? `${file.name} is already indexed.`
            : `${result.filename || file.name} was indexed successfully.`),
      });
      await onRefresh();
    } catch (uploadError) {
      if (uploadError instanceof MissingUpload) setRetryJob(uploadError.job);
      setUploadResult({ type: "error", message: getErrorMessage(uploadError) });
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="page documents-page">
      <h1 className="sr-only">Document library</h1>
      <div className="library-toolbar">
        <div className="filters">
          {["All", "Papers", "Reports", "Books", "Notes", "Saved"].map((label) => (
            <button key={label} aria-pressed={tab === label} onClick={() => setTab(label)}>
              {label}
            </button>
          ))}
        </div>
        <div className="toolbar-right">
          <select
            aria-label="Sort documents"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
          >
            <option>Newest</option>
            <option>Oldest</option>
            <option>A–Z</option>
          </select>
          <div className="view-toggle">
            <button
              aria-pressed={view === "grid"}
              onClick={() => setView("grid")}
              aria-label="Grid view"
            >
              <Grid2X2 size={17} />
            </button>
            <button
              aria-pressed={view === "list"}
              onClick={() => setView("list")}
              aria-label="List view"
            >
              <List size={18} />
            </button>
          </div>
          {!demo && (
            <button onClick={onRefresh} aria-label="Refresh documents">
              <RefreshCw size={16} />
            </button>
          )}
          {controls && (
            <button
              disabled={busy || uploading}
              aria-label={trash ? "Hide Trash" : "Show Trash"}
              title="Trash"
              aria-pressed={!!trash}
              onClick={() => (trash ? setTrash(null) : void updateTrash())}
            >
              <Trash2 size={16} />
            </button>
          )}
        </div>
      </div>
      {tab === "Saved" && <p className="hint">Bookmarks last until you sign out or refresh.</p>}
      {!demo && ["Papers", "Reports", "Books", "Notes"].includes(tab) && (
        <p className="hint">Categories are estimated from filenames.</p>
      )}
      {action === "search" && (
        <div className="search-box">
          <Search size={18} />
          <input
            ref={searchBox}
            value={search}
            placeholder="Search documents"
            aria-label="Search documents"
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setAction(null);
            }}
          />
          <button
            onClick={() => {
              setAction(null);
              setSearch("");
            }}
            aria-label="Clear search"
          >
            <X size={18} />
          </button>
        </div>
      )}
      {trashError && <div role="alert">{trashError}</div>}
      {trash && (
        <section
          aria-label="Trash"
          className="mb-5 rounded-xl border border-neutral-800 bg-neutral-950 p-5"
        >
          <h3 className="font-semibold">Trash · {trash.length}</h3>
          <p className="mt-1 text-sm text-neutral-400">
            Hidden from search. Items stay here until restored and still count toward your quota.
          </p>
          {trash.map((record) => (
            <div
              key={record.document_id}
              className="mt-3 flex items-center justify-between gap-3 border-t border-neutral-800 pt-3"
            >
              <span className="truncate text-sm" title={record.filename}>
                {record.filename} · v{record.version}
              </span>
              <button
                className="button secondary small"
                disabled={busy || uploading}
                onClick={() => void updateTrash(record)}
              >
                Restore
              </button>
            </div>
          ))}
        </section>
      )}
      <div hidden={!showUpload}>
        {documents.length > 0 && !uploading && (
          <button
            onClick={() => setAction(null)}
            className="float-right p-3"
            aria-label="Close upload"
          >
            <X size={18} />
          </button>
        )}
        <aside
          aria-label="Upload privacy"
          className="mb-4 rounded-xl border border-neutral-800 bg-neutral-950 px-5 py-4 text-sm leading-6 text-neutral-300"
        >
          <strong className="text-white">Use non-sensitive PDFs for this demo.</strong> After
          indexing, we remove the temporary PDF and keep extracted text, embeddings and version
          history. When you ask a question, we send it, relevant passages and recent chat context to
          Groq. Trash hides documents from search and lets you restore them. It does not erase
          stored data.
        </aside>
        <section
          className={`upload-zone ${dragging ? "is-dragging" : ""} ${uploading ? "is-uploading" : ""}`}
          onDragEnter={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={(event) => {
            if (event.currentTarget === event.target) setDragging(false);
          }}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            void handleFile(event.dataTransfer.files[0]);
          }}
        >
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            hidden
            onChange={(event) => {
              void handleFile(event.target.files?.[0]);
              event.currentTarget.value = "";
            }}
          />
          <div className="upload-icon">
            {uploading ? <LoaderCircle size={25} className="spin" /> : <CloudUpload size={25} />}
          </div>
          <div>
            <h3 role="status">{uploading ? stage : "Drop a PDF to start indexing"}</h3>
            <p>
              {uploading
                ? "Use Resume indexing if you leave this page."
                : "Upload a PDF with selectable text or a clear English scan."}
            </p>
            {!uploading && (
              <button className="text-button mt-2" onClick={checkPending}>
                Resume indexing
              </button>
            )}
          </div>
          {uploading ? (
            stage === "Uploading PDF" && (
              <div
                className="upload-progress"
                role="progressbar"
                aria-label="PDF transfer"
                aria-valuenow={progress?.percent || 0}
              >
                <div>
                  <span style={{ width: `${progress?.percent || 0}%` }} />
                </div>
                <strong>{progress?.percent || 0}%</strong>
              </div>
            )
          ) : (
            <button className="button secondary" onClick={() => inputRef.current?.click()}>
              <Plus size={17} /> Select PDF
            </button>
          )}
        </section>
      </div>
      {retryJob && !uploading && (
        <div className="mb-4 flex gap-3">
          <button className="button secondary small" onClick={() => retryPicker.current?.click()}>
            Retry with original PDF
          </button>
          <input
            hidden
            ref={retryPicker}
            type="file"
            accept=".pdf,application/pdf"
            aria-label="Retry original PDF"
            onChange={(event) => {
              void handleFile(event.target.files?.[0], undefined, retryJob);
              event.target.value = "";
            }}
          />
        </div>
      )}
      {uploadResult && (
        <div
          role={uploadResult.type === "error" ? "alert" : "status"}
          className={`upload-result ${uploadResult.type}`}
        >
          {uploadResult.type === "error" ? (
            <CircleAlert size={18} />
          ) : uploadResult.type === "skipped" ? (
            <Clock3 size={18} />
          ) : (
            <CircleCheck size={18} />
          )}
          <div>
            <strong>{uploadResult.type.toUpperCase()}</strong>
            <span>{uploadResult.message}</span>
          </div>
          <button onClick={() => setUploadResult(null)} aria-label="Dismiss upload status">
            <X size={16} />
          </button>
        </div>
      )}
      {error && <InlineError message={error} onRetry={onRefresh} />}

      <section className="library-section">
        {loading ? (
          <DocumentSkeleton rows={4} />
        ) : filtered.length ? (
          <div className={`document-library ${view}`}>
            {filtered.map((document) => (
              <article className="document-card" key={document.document_id}>
                <button
                  className="cover-button"
                  aria-label={"Research " + document.filename}
                  onClick={() => ask([document.document_id])}
                >
                  <Cover name={document.filename} />
                </button>
                <div className="card-info">
                  <button
                    className="card-title"
                    title={document.filename}
                    onClick={() => ask([document.document_id])}
                  >
                    {cleanTitle(document.filename)}
                  </button>
                  <span>· {demo ? category(document, true) : "v" + document.version}</span>
                  <button
                    aria-label={"Bookmark " + document.filename}
                    aria-pressed={saved.includes(document.document_id)}
                    onClick={() => toggle(document.document_id)}
                  >
                    <Bookmark
                      size={18}
                      fill={saved.includes(document.document_id) ? "currentColor" : "none"}
                    />
                  </button>
                  <button
                    aria-label={"Ask about " + document.filename}
                    onClick={() => ask([document.document_id])}
                  >
                    <ArrowUpRight size={21} />
                  </button>
                </div>
                {!demo && (
                  <div className="document-card-meta">
                    <span title={"Document #" + document.document_id}>
                      #{document.document_id} · {document.chunks} chunks
                    </span>
                    <VersionActions
                      key={document.version}
                      record={document}
                      disabled={uploading}
                      onSelect={(file) => {
                        setAction("upload");
                        void handleFile(file, document);
                      }}
                    />
                    {controls && (
                      <button
                        disabled={busy || uploading}
                        title="Move to Trash"
                        aria-label={"Move " + document.filename + " to Trash"}
                        onClick={() => void updateTrash(document, true)}
                      >
                        <Trash2 size={15} />
                      </button>
                    )}
                  </div>
                )}
              </article>
            ))}
          </div>
        ) : tab !== "All" || (search && action === "search") ? (
          <div className="simple-empty">
            <Search size={24} />
            <h3>No matching documents</h3>
            <button
              onClick={() => {
                setTab("All");
                setSearch("");
              }}
            >
              Show all documents
            </button>
          </div>
        ) : null}
      </section>
      {documents.length > 0 && (
        <form
          className="quick-ask"
          onSubmit={(e) => {
            e.preventDefault();
            if (query.trim()) ask(ids, query.trim());
          }}
        >
          <span className="star">✦</span>
          <input
            required
            maxLength={2000}
            aria-label="Ask your library"
            placeholder="Ask your library…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="button" onClick={pick} aria-label="Choose sources">
            {ids.length ? ids.length + " selected" : "All documents"} ▾
          </button>
          <button type="submit" aria-label="Ask question" className="send" disabled={!query.trim()}>
            <ArrowUp size={19} />
          </button>
        </form>
      )}
    </div>
  );
}

function VersionActions({
  record,
  disabled,
  onSelect,
}: {
  record: DocumentRecord;
  disabled: boolean;
  onSelect: (file: File) => void;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [versions, setVersions] = useState<DocumentRecord[]>([]);
  const [error, setError] = useState("");
  async function showHistory() {
    dialog.current?.showModal();
    setError("");
    try {
      setVersions(await getVersions(record.document_id));
    } catch (e) {
      setError(getErrorMessage(e));
    }
  }
  return (
    <div className="flex items-center gap-3">
      {record.version > 1 && (
        <button
          className="text-button"
          onClick={showHistory}
          aria-label={`Version history for ${record.filename}`}
          title="Version history"
        >
          <Clock3 size={16} />
        </button>
      )}
      <button
        className="text-button disabled:opacity-50"
        disabled={disabled}
        aria-label={`Upload new version of ${record.filename}`}
        onClick={() => picker.current?.click()}
      >
        New version
      </button>
      <input
        type="file"
        accept=".pdf,application/pdf"
        hidden
        ref={picker}
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) onSelect(file);
        }}
      />
      <dialog
        ref={dialog}
        aria-label="Version history"
        className="m-auto w-96 max-w-[90vw] rounded-xl p-5 text-sm text-neutral-100 shadow-xl backdrop:bg-slate-950/40"
      >
        <div className="flex items-center justify-between pb-3">
          <strong>Version history · #{record.document_id}</strong>
          <button aria-label="Close history" onClick={() => dialog.current?.close()}>
            <X size={18} />
          </button>
        </div>
        {error ||
          (versions.length
            ? versions.map((v) => (
                <div key={v.version} className="border-t border-neutral-800 py-3">
                  <div className="break-all">{v.filename}</div>
                  <div className="text-xs text-neutral-400">
                    Version {v.version} · {v.chunks} chunks
                    {v.version === versions[0].version && " · Current"}
                  </div>
                </div>
              ))
            : "Loading history…")}
      </dialog>
    </div>
  );
}

function ActivityPage({
  documents,
  connection,
  loading,
}: {
  documents: DocumentRecord[];
  connection: ConnectionState;
  loading: boolean;
}) {
  const chunks = documents.reduce((sum, document) => sum + document.chunks, 0);
  return (
    <div className="page activity-page">
      <section className="page-intro">
        <span className="section-kicker">WORKSPACE SIGNAL</span>
        <h2>What your backend can see.</h2>
        <p>A transparent view of currently available system data—without invented analytics.</p>
      </section>
      <div className="activity-composition">
        <section className="system-snapshot">
          <div className="section-heading">
            <div>
              <span className="eyebrow">LIVE SNAPSHOT</span>
              <h3>Current state</h3>
            </div>
            <ConnectionBadge state={connection} />
          </div>
          <div className="snapshot-rows">
            <div>
              <span>
                <FileCheck2 size={18} /> Indexed documents
              </span>
              <strong>{loading ? "—" : documents.length}</strong>
            </div>
            <div>
              <span>
                <Database size={18} /> Available chunks
              </span>
              <strong>{loading ? "—" : chunks.toLocaleString()}</strong>
            </div>
            <div>
              <span>
                <Server size={18} /> API connection
              </span>
              <strong>
                {connection === "connected"
                  ? "Available"
                  : connection === "checking"
                    ? "Checking"
                    : "Unavailable"}
              </strong>
            </div>
          </div>
        </section>
        <aside className="tracking-note">
          <div className="tracking-icon">
            <Activity size={23} />
          </div>
          <span className="eyebrow">DATA POLICY</span>
          <h3>Activity history is not tracked.</h3>
          <p>
            The current backend does not provide query counts, processing times, retrieval accuracy,
            or persistent user events.
          </p>
          <div className="not-tracked-list">
            {["Query history", "Processing metrics", "Retrieval analytics"].map((item) => (
              <span key={item}>
                <X size={13} /> {item}
              </span>
            ))}
          </div>
        </aside>
      </div>
      <section className="indexed-ledger">
        <div className="section-heading">
          <div>
            <span className="eyebrow">AVAILABLE RECORDS</span>
            <h3>Document index</h3>
          </div>
          <span>{documents.length} total</span>
        </div>
        {documents.length ? (
          documents.map((document, index) => (
            <div className="ledger-row" key={document.document_id}>
              <span className="ledger-index">{String(index + 1).padStart(2, "0")}</span>
              <FileText size={17} />
              <strong>{document.filename}</strong>
              <span>{document.chunks} chunks</span>
              <span className="ledger-status">
                <span /> Indexed
              </span>
            </div>
          ))
        ) : (
          <div className="ledger-empty">No indexed document records are currently available.</div>
        )}
      </section>
    </div>
  );
}

function SettingsPage({
  account,
  connection,
  onRefresh,
  close,
  changing,
  error,
}: {
  account: Account;
  connection: ConnectionState;
  onRefresh: () => void;
  close?: () => void;
  changing: boolean;
  error: string;
}) {
  return (
    <div className="page settings-page">
      <section className="page-intro">
        <span className="section-kicker">CONFIGURATION</span>
        <h2>Workspace settings.</h2>
        <p>Connection and application details for this workspace.</p>
      </section>
      <div className="settings-layout">
        <div className="settings-content">
          <section className="settings-group">
            <div className="setting-row">
              <div>
                <strong>Google account ID</strong>
                <span>{account.email}</span>
              </div>
              <code>{account.sub}</code>
            </div>
          </section>
          <section className="settings-group">
            <div className="settings-heading">
              <div>
                <span className="eyebrow">BACKEND</span>
                <h3>API connection</h3>
              </div>
              <ConnectionBadge state={connection} />
            </div>
            <div className="setting-row">
              <div>
                <strong>Base URL</strong>
                <span>The FastAPI service used for documents and research.</span>
              </div>
              <code>{API_BASE_URL}</code>
            </div>
            <div className="setting-row">
              <div>
                <strong>Connection status</strong>
                <span>Health is checked against the configured backend.</span>
              </div>
              <button className="button secondary small" onClick={onRefresh}>
                <RefreshCw size={15} /> Check again
              </button>
            </div>
          </section>
          <section className="settings-group">
            <div className="settings-heading">
              <div>
                <span className="eyebrow">ABOUT</span>
                <h3>Application</h3>
              </div>
            </div>
            <div className="setting-row">
              <div>
                <strong>Index</strong>
                <span>Your documents. Connected intelligence.</span>
              </div>
              <span className="version">Index UI</span>
            </div>
            <div className="setting-row">
              <div>
                <strong>Conversation storage</strong>
                <span>Research messages live in browser memory for this session only.</span>
              </div>
              <span className="local-label">Session only</span>
            </div>
          </section>
          {close && (
            <section className="settings-group">
              <div className="setting-row">
                <div>
                  <strong>Close workspace</strong>
                  <span>
                    Hide your library and stop new queries and uploads. Your data stays recoverable.
                    Your Google account is unaffected.
                  </span>
                </div>
                <button className="button secondary small" disabled={changing} onClick={close}>
                  Close workspace
                </button>
              </div>
              {error && <div role="alert">{error}</div>}
            </section>
          )}
          <div className="settings-callout">
            <CircleAlert size={18} />
            <div>
              <strong>Backend configuration is external</strong>
              <p>
                Authentication, API keys, and server settings are intentionally not exposed in this
                frontend.
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function InlineError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="inline-error">
      <CircleAlert size={18} />
      <span>{message}</span>
      <button onClick={onRetry}>
        <RefreshCw size={14} /> Retry
      </button>
    </div>
  );
}

function DocumentSkeleton({ rows }: { rows: number }) {
  return (
    <div className="skeleton-list">
      {Array.from({ length: rows }, (_, index) => (
        <div key={index}>
          <span />
          <span />
          <span />
        </div>
      ))}
    </div>
  );
}

function EmptyDocuments({ onUpload }: { onUpload: () => void }) {
  return (
    <div className="empty-documents">
      <div>
        <FolderOpen size={25} />
      </div>
      <h3>Your library is ready</h3>
      <p>Upload the first PDF to begin building a searchable knowledge base.</p>
      <button className="text-button" onClick={onUpload}>
        Upload a document <ArrowRight size={15} />
      </button>
    </div>
  );
}

export default App;
