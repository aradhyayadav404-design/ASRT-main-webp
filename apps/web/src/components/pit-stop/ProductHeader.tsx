import type { ReactNode } from "react";
import { formatInr, type PitStopProductDetail } from "@/lib/marketplace-api";

type Header = Pick<PitStopProductDetail, "brand" | "category_label" | "image_url" | "name" | "variant" |
  "description" | "model" | "sponsored_label" | "min_price_inr">;

export function ProductHeader({ product, children }: { product: Header; children?: ReactNode }) {
  return (
    <section className="asrt-panel asrt-panel-chamfer mt-6 p-6">
      <div className="flex flex-wrap items-start gap-6 [overflow-wrap:anywhere]">
        {/^https?:\/\//i.test(product.image_url) && <img src={product.image_url} alt={product.name}
          loading="lazy" referrerPolicy="no-referrer" className="h-52 w-52 max-w-full object-contain" />}
        <div className="min-w-0 flex-[1_1_280px]">
          <span className="font-mono text-xs uppercase tracking-widest text-asrt-goldLight">
            {product.brand} · {product.category_label}
          </span>
          <h1 className="mt-2 font-display text-4xl font-extrabold uppercase text-white">
            {product.name}
          </h1>
          <p className="mt-2 font-mono text-xs text-asrt-muted">{product.model} · {product.variant}</p>
          {product.description && <p className="mt-4 whitespace-pre-line text-sm leading-relaxed text-asrt-muted">{product.description}</p>}
          {product.sponsored_label && (
            <span className="mt-3 inline-block border border-amber-400/40 bg-amber-500/10 px-2.5 py-1 font-mono text-xs uppercase text-amber-300">
              {product.sponsored_label}
            </span>
          )}
        </div>
        {product.min_price_inr !== null && (
          <div className="border border-white/10 bg-black/40 px-6 py-4 text-right">
            <p className="font-mono text-xs uppercase text-asrt-muted">Lowest listed price</p>
            <p className="mt-1 font-display text-4xl font-extrabold text-white">{formatInr(product.min_price_inr)}</p>
          </div>
        )}
      </div>
      {children}
    </section>
  );
}
