"use client";

import { useEffect, useState } from "react";
import { ArticleView, type Article } from "@/components/public/NewsHubClient";
import { adminApi, adminRequest } from "@/lib/admin-api";
import { DraftPreview, ImageField, RevisionTools, button, primary, type Notify } from "./EditorialTools";

type Story = Article & {
  id?: string; slug?: string; status: string; scheduled_publish_at: string | null; is_featured: boolean;
};
const blank: Story = { title: "", category: "ASRT Announcements", excerpt: "", body_markdown: "",
  cover_image_url: "", published_at: null, scheduled_publish_at: null, status: "draft", is_featured: false };

function localTime(iso: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function NewsEditor({ owner, onNotify }: { owner: boolean; onNotify: Notify }) {
  const [stories, setStories] = useState<Story[]>([]);
  const [story, setStory] = useState(blank);
  const [saving, setSaving] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    adminRequest<Story[]>("/admin/news", { signal: controller.signal }).then(setStories)
      .catch(err => { if (!controller.signal.aborted) onNotify("err", err.message); });
    return () => controller.abort();
  }, [revision, onNotify]);
  const edit = (patch: Partial<Story>) => setStory(prev => ({ ...prev, ...patch }));

  async function submit() {
    if (story.status !== "draft" && !window.confirm("Save this article as " + story.status + "?")) return;
    if (stories.find(s => s.id === story.id)?.status === "published" && story.status === "draft"
      && !window.confirm("Unpublish the current article and save as draft?")) return;
    setSaving(true);
    try {
      const payload = { ...story, scheduled_publish_at: story.status === "scheduled" ? story.scheduled_publish_at : null };
      const saved = story.id ? await adminApi.updateNews(story.id, payload) : await adminApi.createNews(payload);
      setStory({ ...payload, id: String(saved.id), slug: story.slug || String(saved.slug) });
      setRevision(n => n + 1);
      onNotify("ok", "Article saved as " + saved.status + ". Distribution is managed separately in Notifications.");
    } catch (err) { onNotify("err", err instanceof Error ? err.message : "Could not save article."); }
    finally { setSaving(false); }
  }

  return <section className="space-y-5 border-t border-white/10 pt-6">
    <h2 className="font-display text-3xl font-bold uppercase">Newsroom</h2>
    <div className="flex flex-wrap gap-2">
      <select aria-label="Choose article" className="asrt-input max-w-xl" value={story.id || ""}
        onChange={e => setStory(stories.find(s => s.id === e.target.value) || blank)}>
        <option value="">New article</option>
        {stories.map(s => <option key={s.id} value={s.id}>{s.status} · {s.title}</option>)}
      </select>
      {story.slug && story.status === "published" && <a href={"/news/" + story.slug} target="_blank" rel="noopener" className={button}>View live</a>}
    </div>
    <form onSubmit={e => { e.preventDefault(); void submit(); }} className="grid gap-4 text-sm">
      <div className="grid gap-3 sm:grid-cols-2">
        <label>Title<input className="asrt-input mt-1" required minLength={3} maxLength={220} value={story.title} onChange={e => edit({title:e.target.value})} /></label>
        <label>Category<input className="asrt-input mt-1" required list="asrt-categories" maxLength={64} value={story.category} onChange={e => edit({category:e.target.value})} /></label>
        <datalist id="asrt-categories">{["ASRT Announcements", "Racing", "Sim Shepherds", "Partners", "Community"].map(c => <option key={c}>{c}</option>)}</datalist>
      </div>
      <label>Summary<textarea className="asrt-input mt-1" maxLength={400} value={story.excerpt} onChange={e => edit({excerpt:e.target.value})} /></label>
      <label>Article<textarea className="asrt-input mt-1" required rows={7} maxLength={50000} value={story.body_markdown} onChange={e => edit({body_markdown:e.target.value})} /></label>
      <ImageField label="Cover image" value={story.cover_image_url} change={value => edit({cover_image_url:value})} onNotify={onNotify} />
      <label><input type="checkbox" checked={story.is_featured} onChange={e => edit({is_featured:e.target.checked})} /> Feature on homepage</label>
      <DraftPreview><ArticleView article={story} /></DraftPreview>
      {owner && <RevisionTools key={revision} resource={"news-" + (story.id || "new")} content={story}
        restore={v => setStory({ ...blank, ...v, id:story.id, slug:story.slug })} onNotify={onNotify} />}
      <div className="flex flex-wrap items-end gap-3">
        <label>Publication<select className="asrt-input mt-1" value={story.status} onChange={e => edit({status:e.target.value})}>
          <option value="draft">Draft / unpublish</option><option value="published">Publish now</option>
          <option value="scheduled">Schedule</option><option value="archived">Archive</option>
        </select></label>
        {story.status === "scheduled" && <label>Publish in {Intl.DateTimeFormat().resolvedOptions().timeZone}
          <input type="datetime-local" className="asrt-input mt-1" required value={localTime(story.scheduled_publish_at)}
            onChange={e => edit({scheduled_publish_at:e.target.value ? new Date(e.target.value).toISOString() : null})} /></label>}
        <button className={primary} disabled={saving}>{saving ? "Saving…" : "Save article"}</button>
        {story.id && owner && <button type="button" className={button} disabled={saving} onClick={async () => {
          if (!story.id || !window.confirm("Permanently delete this article?")) return;
          try { await adminApi.deleteNews(story.id); setStory(blank); setRevision(n => n + 1); onNotify("ok", "Article deleted."); }
          catch (err) { onNotify("err", err instanceof Error ? err.message : "Delete failed."); }
        }}>Delete</button>}
      </div>
    </form>
  </section>;
}

