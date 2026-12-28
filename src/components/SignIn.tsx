import { useEffect, useRef, useState } from "react";
import { getErrorMessage, getSignInConfig, verifyAccount } from "../api/client";
import { CoverFan } from "./Cover";
import { ArrowUpRight, Play, X } from "lucide-react";
import { Brand } from "./Brand";

type Account = Awaited<ReturnType<typeof verifyAccount>>;
declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize(options: {
            client_id: string;
            callback: (response: { credential: string }) => void;
          }): void;
          renderButton(target: HTMLElement, options: object): void;
        };
      };
    };
  }
}

async function loadGoogle() {
  if (window.google?.accounts.id) return;
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.onload = () => resolve();
    script.onerror = () =>
      reject(new Error("Google sign-in could not load. Check your connection."));
    document.head.appendChild(script);
  });
}

export function SignIn({
  onSuccess,
  onSample,
}: {
  onSample: () => void;
  onSuccess: (token: string, account: Account) => void;
}) {
  const login = useRef<HTMLDialogElement>(null);
  const loginTarget = useRef<HTMLDivElement>(null);
  const info = useRef<HTMLDialogElement>(null);
  const button = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("Loading sign-in…");
  useEffect(() => {
    let disposed = false;
    let pending = false;
    async function start() {
      const { client_id } = await getSignInConfig();
      if (disposed) return;
      await loadGoogle();
      if (disposed || !button.current) return;
      const google = window.google?.accounts.id;
      if (!google) throw new Error("Google sign-in is unavailable.");
      google.initialize({
        client_id,
        callback: async ({ credential }) => {
          if (disposed || pending) return;
          pending = true;
          setError("");
          setStatus("Verifying your account…");
          try {
            const user = await verifyAccount(credential);
            if (!disposed) onSuccess(credential, user);
          } catch (err) {
            if (!disposed) setError(getErrorMessage(err));
          } finally {
            pending = false;
            if (!disposed) setStatus("");
          }
        },
      });
      google.renderButton(button.current, {
        theme: "outline",
        text: "continue_with",
        width: 252,
        size: "large",
        shape: "pill",
      });
      setStatus("");
    }
    start().catch((err) => {
      if (!disposed) {
        setStatus("");
        setError(getErrorMessage(err));
      }
    });
    return () => {
      disposed = true;
    };
  }, [onSuccess]);
  return (
    <main className="landing">
      <header className="topbar">
        <Brand />
        <nav className="flex gap-6">
          <button onClick={() => info.current?.showModal()}>How it works</button>
          <a
            className="inline-flex items-center gap-1"
            href="https://github.com/babavilasagaram/multi-document-rag-system"
            target="_blank"
            rel="noreferrer"
          >
            GitHub <ArrowUpRight size={17} />
          </a>
        </nav>
        <button
          className="button primary small"
          onClick={() => {
            login.current?.showModal();
            if (loginTarget.current && !status && window.google?.accounts.id) {
              loginTarget.current.replaceChildren();
              window.google.accounts.id.renderButton(loginTarget.current, {
                theme: "outline",
                shape: "pill",
                size: "large",
                text: "continue_with",
                width: 252,
              });
            }
          }}
          disabled={!!status}
        >
          Sign in <ArrowUpRight size={16} />
        </button>
      </header>
      <section className="landing-copy">
        <div className="eyebrow">
          <span className="star">✦</span> AI Research Workspace
        </div>
        <h1>
          Ask your PDFs.
          <br />
          <span>See the evidence.</span>
        </h1>
        <p>Search across documents, ask follow-ups, and trace answers to the page.</p>
        <div className="landing-actions">
          <div
            className="google-button"
            ref={button}
            hidden={!!error && !button.current?.childElementCount}
          />
          {status && <span role="status">{status}</span>}
          <button className="button secondary" onClick={onSample}>
            <Play size={17} fill="currentColor" />
            Try a sample
          </button>
        </div>
        {error && (
          <div role="alert">
            {error}{" "}
            <button className="underline" onClick={() => window.location.reload()}>
              Retry
            </button>
          </div>
        )}
      </section>
      <CoverFan />
      <dialog ref={login} className="research-dialog">
        <div className="research-title">
          <strong>Sign in to Index</strong>
          <button aria-label="Close dialog" onClick={() => login.current?.close()}>
            <X />
          </button>
        </div>
        <p className="mb-5">Use your Google account to access your private library.</p>
        <div className="google-button" ref={loginTarget} />
        {status && <p role="status">{status}</p>}
        {error && (
          <p role="alert">
            {error} <button onClick={() => window.location.reload()}>Retry</button>
          </p>
        )}
      </dialog>
      <dialog ref={info} className="research-dialog">
        <div className="research-title">
          <strong>How it works</strong>
          <button aria-label="Close dialog" onClick={() => info.current?.close()}>
            <X />
          </button>
        </div>
        <ol className="list-decimal pl-5 space-y-4">
          <li>
            Sign in with Google and upload a non-sensitive PDF. Index extracts the text and keeps
            earlier versions.
          </li>
          <li>
            Choose a document or search your whole library. Groq receives your question, recent
            context and matching passages.
          </li>
          <li>
            Open a numbered citation to read the indexed text. Choose the original PDF on your
            device to verify the layout.
          </li>
        </ol>
        <button className="button primary mt-6" onClick={onSample}>
          Explore sample library
        </button>
      </dialog>
    </main>
  );
}
