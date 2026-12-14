"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Calendar, Newspaper } from "lucide-react";

import { PUBLIC_API_BASE } from "@/lib/api";
import { resolveApiMediaUrl } from "@/lib/driver-api";
import type { NewsCard } from "@/types/platform";

export function NewsHubClient() {
  const [articles, setArticles] = useState<NewsCard[]>([]);
  const [category, setCategory] = useState("all");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(`${PUBLIC_API_BASE}/public/news`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setArticles(Array.isArray(d) ? d : []))
      .catch(() => setArticles([]))
      .finally(() => setLoading(false));
  }, []);

  const categories = Array.from(new Set(articles.map((a) => a.category)));
  const filtered = category === "all" ? articles : articles.filter((a) => a.category === category);

  return (
    <div className="min-h-screen bg-asrt-bg">
      <section className="relative overflow-hidden border-b border-white/[0.08] py-16 lg:py-20">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-gold-radial" />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-telemetry-grid opacity-20"
        />
        <div className="relative z-10 mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="mb-4 inline-flex items-center gap-3 font-mono text-[11px] uppercase tracking-[0.22em] text-asrt-muted">
            <span className="text-asrt-goldLight">05</span>
            <span className="h-px w-6 bg-white/15" />
            <span>PADDOCK BRIEFING &amp; ANNOUNCEMENTS</span>
          </div>
          <h1 className="font-display text-5xl font-extrabold uppercase leading-[0.94] text-white sm:text-6xl">
            ASRT Newsroom
          </h1>
          <p className="mt-4 max-w-2xl text-base leading-relaxed text-asrt-muted">
            Official ASRT announcements, championship briefings, Sim Shepherds updates, and
            community news. Only published articles appear publicly.
          </p>
        </div>
      </section>

      <section className="py-14 lg:py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          {categories.length > 0 && (
            <div className="mb-8 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setCategory("all")}
                className={`border px-3 py-1.5 font-mono text-[11px] uppercase ${
                  category === "all"
                    ? "border-asrt-accent bg-asrt-accent/20 text-white"
                    : "border-white/10 text-asrt-muted hover:text-white"
                }`}
              >
                All Categories
              </button>
              {categories.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategory(cat)}
                  className={`border px-3 py-1.5 font-mono text-[11px] uppercase ${
                    category === cat
                      ? "border-asrt-accent bg-asrt-accent/20 text-white"
                      : "border-white/10 text-asrt-muted hover:text-white"
                  }`}
                >
                  {cat}
                </button>
              ))}
            </div>
          )}

          {loading ? (
            <p className="font-mono text-xs uppercase text-asrt-muted">Loading dispatches...</p>
          ) : filtered.length > 0 ? (
            <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {filtered.map((art) => (
                <Link
                  key={art.id}
                  href={`/news/${art.slug}`}
                  className="asrt-panel asrt-panel-chamfer asrt-card-hover group flex flex-col justify-between p-6"
                >
                  <div>
                    {art.cover_image_url && (
                      <img
                        src={resolveApiMediaUrl(art.cover_image_url)}
                        alt={art.title}
                        className="mb-4 aspect-[16/9] w-full rounded-sm border border-white/10 object-cover"
                      />
                    )}
                    <span className="font-mono text-[10px] uppercase tracking-wider text-asrt-accent">
                      {art.category}
                    </span>
                    <h2 className="mt-2 font-display text-2xl font-bold uppercase text-white group-hover:text-asrt-accent">
                      {art.title}
                    </h2>
                    {art.excerpt && (
                      <p className="mt-2 line-clamp-3 text-sm text-asrt-muted">{art.excerpt}</p>
                    )}
                  </div>
                  <div className="mt-5 flex items-center justify-between border-t border-white/[0.06] pt-3 font-mono text-[11px] uppercase text-asrt-muted group-hover:text-white">
                    <span>
                      {art.published_at ? new Date(art.published_at).toLocaleDateString() : "Published"}
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 text-asrt-accent" />
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <div className="asrt-panel p-10 text-center">
              <Newspaper className="mx-auto h-10 w-10 text-asrt-accent/70" />
              <h2 className="mt-4 font-display text-3xl font-bold uppercase text-white">
                No Published Dispatches Yet
              </h2>
              <p className="mx-auto mt-3 max-w-xl text-sm text-asrt-muted">
                Articles published from the Owner Admin Control Centre appear here immediately while
                drafts and scheduled posts stay private until publication.
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export function NewsArticleDetailClient({ slug }: { slug: string }) {
  const [article, setArticle] = useState<Article | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(`${PUBLIC_API_BASE}/public/news/${encodeURIComponent(slug)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setArticle)
      .catch(() => setArticle(null))
      .finally(() => setLoading(false));
  }, [slug]);

  if (loading) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase text-asrt-muted">
        Loading article...
      </div>
    );
  }
  if (!article) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center">
        <p className="font-display text-3xl font-bold uppercase text-white">Article Not Found</p>
        <Link href="/news" className="mt-4 inline-flex items-center gap-2 text-xs text-asrt-accent">
          <ArrowLeft className="h-4 w-4" /> Back to Newsroom
        </Link>
      </div>
    );
  }

  return <ArticleView article={article} />;
}

export interface Article {
  title: string;
  excerpt: string;
  body_markdown: string;
  category: string;
  cover_image_url: string;
  published_at: string | null;
}

export function ArticleView({ article }: { article: Article }) {
  return (
    <article className="min-h-screen bg-asrt-bg py-12 lg:py-16">
      <div className="mx-auto max-w-4xl px-4 sm:px-6 lg:px-8">
        <Link
          href="/news"
          className="inline-flex items-center gap-2 font-mono text-xs uppercase text-asrt-muted hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Back to ASRT Newsroom</span>
        </Link>

        <div className="asrt-panel asrt-panel-chamfer mt-6 p-8 lg:p-10">
          <div className="flex items-center gap-3 font-mono text-xs uppercase text-asrt-accent">
            <span>{article.category}</span>
            {article.published_at && (
              <span className="inline-flex items-center gap-1 text-asrt-muted">
                <Calendar className="h-3.5 w-3.5" />
                {new Date(article.published_at).toLocaleDateString()}
              </span>
            )}
          </div>
          <h1 className="mt-3 font-display text-4xl font-extrabold uppercase text-white sm:text-5xl">
            {article.title}
          </h1>
          {article.excerpt && <p className="mt-3 text-lg text-asrt-muted">{article.excerpt}</p>}
          {article.cover_image_url && (
            <img
              src={resolveApiMediaUrl(article.cover_image_url)}
              alt={article.title}
              className="mt-6 w-full rounded-sm border border-white/10 object-cover"
            />
          )}
          <div className="mt-8 border-t border-white/[0.08] pt-6 text-base leading-relaxed text-asrt-text whitespace-pre-line">
            {article.body_markdown}
          </div>
        </div>
      </div>
    </article>
  );
}
