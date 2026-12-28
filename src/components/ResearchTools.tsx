import { useEffect, useRef, useState, type ReactNode } from "react";
import { Cover, cleanTitle } from "./Cover";
import { samplePassage } from "../sample";
import {
  ArrowUpRight,
  Maximize2,
  Minimize2,
  Minus,
  Plus,
  ThumbsUp,
  ThumbsDown,
  X,
} from "lucide-react";
import { getErrorMessage, previewPage, saveFeedback } from "../api/client";
import type { DocumentRecord, SourceReference } from "../api/types";

function Dialog({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return (
    <dialog className="research-dialog" ref={ref} aria-label={title} onCancel={close}>
      <div className="research-title">
        <strong>{title}</strong>
        <button aria-label="Close dialog" onClick={close}>
          <X size={19} />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function ScopePicker({
  docs,
  ids,
  apply,
  close,
}: {
  docs: DocumentRecord[];
  ids: number[];
  apply: (value: number[]) => void;
  close: () => void;
}) {
  const [picked, setPicked] = useState(ids);
  return (
    <Dialog title="Search documents" close={close}>
      <p>Changing the selection starts a new chat. Leave all unchecked to search your library.</p>
      <div className="scope-list">
        {docs.map((d) => (
          <label key={d.document_id}>
            <input
              type="checkbox"
              checked={picked.includes(d.document_id)}
              onChange={(e) =>
                setPicked(
                  e.target.checked
                    ? [...picked, d.document_id]
                    : picked.filter((id) => id !== d.document_id),
                )
              }
            />
            <span>
              {d.filename}{" "}
              <small>
                #{d.document_id} · v{d.version}
              </small>
            </span>
          </label>
        ))}
      </div>
      <div className="research-actions">
        <button onClick={() => setPicked([])}>Clear selection</button>
        <button className="button primary" onClick={() => apply(picked)}>
          {picked.length ? `Use selected (${picked.length})` : "Use all documents"}
        </button>
      </div>
    </Dialog>
  );
}

async function digest(bytes: ArrayBuffer) {
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function PagePreview({
  source,
  close,
  demo,
  sources,
  select,
}: {
  source: SourceReference;
  close: () => void;
  demo: boolean;
  sources: SourceReference[];
  select: (s: SourceReference) => void;
}) {
  const [scale, zoom] = useState(100);
  const [wide, expand] = useState(false);
  const panel = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = panel.current!;
    const small = window.matchMedia("(max-width: 800px)");
    function layout() {
      el.close();
      if (small.matches) el.showModal();
      else el.show();
    }
    layout();
    small.addEventListener("change", layout);
    return () => {
      small.removeEventListener("change", layout);
      el.close();
    };
  }, []);
  const [data, setData] = useState<Awaited<ReturnType<typeof previewPage>>>();
  const [error, setError] = useState("");
  const [file, setFile] = useState<File>();
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (demo) return;
    let active = true;
    previewPage(source)
      .then((d) => {
        if (active) setData(d);
      })
      .catch((e) => {
        if (active) setError(getErrorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [source, demo]);
  useEffect(() => {
    if (!data || !file) return;
    let active = true;
    let objectUrl = "";
    async function verify(pdf: File, signature: string, expected: string) {
      if (pdf.size > 20 * 1024 * 1024) throw new Error("Choose an original PDF up to 20 MiB.");
      const raw = await digest(await pdf.arrayBuffer());
      const key = await digest(new TextEncoder().encode(raw + signature).buffer);
      if (key !== expected) throw new Error("This file could not be matched to the cited version.");
      if (active) {
        objectUrl = URL.createObjectURL(pdf.slice(0, pdf.size, "application/pdf"));
        setUrl(objectUrl + "#page=" + source.page);
      }
    }
    verify(file, data.signature, data.digest).catch((e) => {
      if (active) setError(getErrorMessage(e));
    });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [data, file, source.page]);
  return (
    <dialog
      ref={panel}
      aria-label="Source preview"
      className={"reader " + (wide ? "expanded" : "")}
      onCancel={close}
    >
      <div className="research-title">
        <strong>Source preview</strong>
        <button
          className="expand"
          aria-label={wide ? "Collapse preview" : "Expand preview"}
          onClick={() => expand(!wide)}
        >
          {wide ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
        </button>
        <button aria-label="Close dialog" onClick={close}>
          <X size={21} />
        </button>
      </div>
      <div className="source-file">
        <Cover name={source.filename} compact />
        <div>
          <strong>{source.filename}</strong>
          <p>
            {demo ? "Sample excerpt" : "#" + source.document_id + " · v" + source.version} · Page{" "}
            {source.page}
          </p>
        </div>
      </div>
      <div className="reader-scroll">
        {!demo && !data && !error && <p role="status">Loading passages…</p>}
        {error && <p role="alert">{error}</p>}
        {data && (
          <div className="original">
            <p>
              Indexed passages may overlap. Choose the same PDF to see the original layout.
              Verification stays on this device.
            </p>
            <input
              aria-label="Choose original PDF"
              type="file"
              accept="application/pdf"
              onChange={(e) => {
                setError("");
                setUrl("");
                setFile(e.target.files?.[0]);
              }}
            />
          </div>
        )}
        {url ? (
          <>
            <a href={url} target="_blank" rel="noopener noreferrer">
              Open verified PDF in a new tab ↗
            </a>
            <iframe src={url} title="Verified PDF preview" />
          </>
        ) : (
          (data || demo) && (
            <article className="paper" style={{ fontSize: scale + "%" }}>
              <div className="paper-header">
                <span>{demo ? "Sample document" : "Indexed passages"}</span>
                <span>{source.page}</span>
              </div>
              <h2>{cleanTitle(source.filename)}</h2>
              {demo && source.document_id === 1 && (
                <div className="diagram" aria-label="Encoder and decoder illustration">
                  <div>
                    <strong>Encoder</strong>
                    <span>Feed-forward</span>
                    <span>Self-attention</span>
                    <b>Input tokens</b>
                  </div>
                  <div>
                    <strong>Decoder</strong>
                    <span>Feed-forward</span>
                    <span>Cross-attention</span>
                    <span>Masked attention</span>
                    <b>Earlier outputs</b>
                  </div>
                </div>
              )}
              {demo ? (
                <p>
                  <mark>{samplePassage(source.document_id, source.page!)}</mark>
                </p>
              ) : (
                data?.passages.map((text, i) => <p key={i}>{text}</p>)
              )}
            </article>
          )
        )}
      </div>
      <footer className="reader-controls">
        <div>
          {sources.map((s, i) => (
            <button
              key={i}
              onClick={() => select(s)}
              aria-pressed={s === source}
              title={s.filename}
            >
              [{i + 1}] p. {s.page}
            </button>
          ))}
        </div>
        {!url && (
          <>
            <button disabled={scale <= 80} aria-label="Zoom out" onClick={() => zoom(scale - 10)}>
              <Minus size={16} />
            </button>
            <span>{scale}%</span>
            <button disabled={scale >= 180} aria-label="Zoom in" onClick={() => zoom(scale + 10)}>
              <Plus size={16} />
            </button>
          </>
        )}
      </footer>
    </dialog>
  );
}

export function Feedback({ id }: { id: string }) {
  const [vote, setVote] = useState<boolean>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function rate(value: boolean) {
    setSaving(true);
    setError("");
    try {
      await saveFeedback(id, value);
      setVote(value);
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="research-actions votes">
      <span role="status">
        {error || (saving ? "Saving…" : vote === undefined ? "" : "Rating saved")}
      </span>
      {[true, false].map((v) => (
        <button
          key={String(v)}
          aria-label={v ? "Helpful answer" : "Unhelpful answer"}
          disabled={saving}
          aria-pressed={vote === v}
          onClick={() => rate(v)}
        >
          {v ? <ThumbsUp size={15} /> : <ThumbsDown size={15} />}
        </button>
      ))}
    </div>
  );
}

export function Citations({
  sources,
  open,
}: {
  sources: SourceReference[];
  open: (source: SourceReference) => void;
}) {
  return (
    <div className="research-actions citations">
      {sources.map((s) => (
        <button key={`${s.document_id}-${s.version}-${s.page}`} onClick={() => open(s)}>
          <Cover name={s.filename} compact />
          <span>
            {s.filename} · #{s.document_id} · p. {s.page}
          </span>
          <ArrowUpRight size={17} />
        </button>
      ))}
    </div>
  );
}
