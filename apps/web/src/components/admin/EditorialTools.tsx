"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { adminApi, adminRequest } from "@/lib/admin-api";
import { resolveMediaUrl } from "@/lib/api";

export type Notify = (type: "ok" | "err", text: string) => void;
export const button = "border border-white/20 px-4 py-2.5 text-xs font-semibold text-white hover:border-asrt-gold disabled:opacity-45";
export const primary = "bg-asrt-gold px-4 py-2.5 text-xs font-semibold text-black hover:bg-asrt-goldLight disabled:opacity-45";

const sizes = { Desktop: 1366, Tablet: 768, Mobile: 390 };

export function DraftPreview({ children }: { children: ReactNode }) {
  const [mode, setMode] = useState<keyof typeof sizes>("Desktop");
  const [doc, setDoc] = useState<Document | null>(null);
  const [container, setContainer] = useState<HTMLDivElement | null>(null);
  const [available, setAvailable] = useState(0);
  const [open, setOpen] = useState(false);
  const scale = Math.min(1, available / sizes[mode]);
  useEffect(() => {
    if (!container) return;
    const observer = new ResizeObserver(([entry]) => setAvailable(entry.contentRect.width));
    observer.observe(container);
    return () => observer.disconnect();
  }, [container]);

  return (
    <details className="min-w-0 border border-white/15 bg-black/25 p-3"
      onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer text-sm text-asrt-goldLight">Preview current draft</summary>
      <div className="my-3 flex flex-wrap gap-2">
        {(Object.keys(sizes) as (keyof typeof sizes)[]).map(name => (
          <button key={name} type="button" aria-pressed={name === mode}
            className={mode === name ? primary : button} onClick={() => setMode(name)}>
            {name} · {sizes[name]}
          </button>
        ))}
      </div>
      <div ref={setContainer} className="relative overflow-hidden" style={{ height: open ? 590 : 0 }}>
        {open && (
          <iframe title="Read-only draft" sandbox="allow-same-origin" srcDoc="<!doctype html><html lang='en'><head></head><body></body></html>"
            onLoad={e => {
              const frame = e.currentTarget.contentDocument;
              if (!frame) return;
              frame.documentElement.className = document.documentElement.className;
              frame.body.className = document.body.className;
              frame.body.style.cssText = document.body.style.cssText;
              document.querySelectorAll("link[rel=stylesheet], style").forEach(node => frame.head.append(node.cloneNode(true)));
              const css = frame.createElement("style");
              css.textContent = "body {margin:0} [style*='opacity: 0;'] {opacity:1 !important}";
              frame.head.append(css);
              setDoc(frame);
            }}
            style={{ width: sizes[mode], height: 590 / (scale || 1), transformOrigin: "top left",
              transform: "scale(" + scale + ")", marginLeft: Math.max(0, (available - sizes[mode]) / 2) }}
          />
        )}
        {open && doc && createPortal(<div inert>{children}</div>, doc.body)}
      </div>
    </details>
  );
}

type Revision<T> = { id: string; stage: string; saved_at: string; content: T };

export function RevisionTools<T>({ resource, content, restore, onNotify }: {
  resource: string; content: T; restore: (item: T) => void; onNotify: Notify;
}) {
  const [items, setItems] = useState<Revision<T>[]>([]);
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setItems([]);
    adminRequest<Revision<T>[]>("/admin/studio/history?resource=" + encodeURIComponent(resource), { signal: controller.signal })
      .then(values => { if (!controller.signal.aborted) setItems(values); })
      .catch(error => { if (!controller.signal.aborted) onNotify("err", error.message); });
    return () => controller.abort();
  }, [resource, refresh, onNotify]);

  async function save() {
    setBusy(true);
    try {
      await adminRequest("/admin/studio/draft?resource=" + encodeURIComponent(resource),
        { method: "POST", body: JSON.stringify(content) });
      setRefresh(n => n + 1);
      onNotify("ok", "Private draft saved. Published content is unchanged.");
    } catch (e) {
      onNotify("err", e instanceof Error ? e.message : "Could not save draft.");
    } finally { setBusy(false); }
  }

  return <div className="flex flex-wrap gap-2">
    <button type="button" className={button} disabled={busy} onClick={save}>Save private draft</button>
    <select aria-label="Load a draft or previous version" className="max-w-full bg-asrt-surface p-2 text-sm"
      value="" onChange={e => {
        const item = items.find(v => v.id === e.target.value);
        if (item && window.confirm("Load this version into the editor? Unsaved changes will be replaced.")) {
          restore(item.content);
          onNotify("ok", "Version loaded. Check the preview and publish to apply it.");
        }
      }}>
      <option value="">Drafts and previous versions ({items.length})</option>
      {items.map(item => <option key={item.id} value={item.id}>
        {item.stage === "draft" ? "Draft" : "Previous"} · {new Date(item.saved_at).toLocaleString()}
      </option>)}
    </select>
  </div>;
}

export function ImageField({ label, value, change, onNotify }: {
  label: string; value: string; change: (url: string) => void; onNotify: Notify;
}) {
  const [busy, setBusy] = useState(false);
  return <div className="space-y-2">
    <label className="block text-sm">{label}
      <input className="asrt-input mt-1" value={value} maxLength={512} placeholder="Library path or HTTPS image URL"
        onChange={e => change(e.target.value)} />
    </label>
    <div className="flex flex-wrap items-center gap-2">
      {value && /^(https:\/\/|\/images\/|\/api\/v1\/public\/media\/)/.test(value) &&
        <img src={resolveMediaUrl(value)} alt="" className="h-12 w-20 object-contain" />}
      <input aria-label={"Upload " + label} type="file" disabled={busy}
        className="max-w-full text-xs file:mr-2 file:bg-white/10 file:p-2 file:text-white"
        accept="image/png,image/jpeg,image/webp"
        onChange={async e => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (!file) return;
          setBusy(true);
          try { change((await adminApi.uploadMedia(file, "cms", label)).public_url); }
          catch (error) { onNotify("err", error instanceof Error ? error.message : "Upload failed."); }
          finally { setBusy(false); }
        }} />
      {busy && <span role="status">Uploading…</span>}
    </div>
  </div>;
}

