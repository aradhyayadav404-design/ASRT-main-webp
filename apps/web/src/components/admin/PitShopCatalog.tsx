"use client";

import { useEffect, useState } from "react";
import { adminApi, type AdminRetailerItem } from "@/lib/admin-api";
import { shopAdmin, type ShopCategory, type ShopOffer, type ShopProduct } from "@/lib/marketplace-api";
import { ProductHeader } from "@/components/pit-stop/ProductHeader";
import { DraftPreview } from "./EditorialTools";

type Props = {
  retailers: AdminRetailerItem[];
  owner: boolean;
  onNotify: (kind: "ok" | "err", message: string) => void;
  refresh: () => Promise<void>;
};

const input = "block mt-1 min-h-11 w-full min-w-0 border border-white/20 bg-black/70 p-2 text-sm text-white";
const button = "min-h-11 border border-white/20 px-4 py-2 font-mono text-xs uppercase text-white hover:border-asrt-gold disabled:opacity-40";
const grid = "grid gap-3 sm:grid-cols-2 xl:grid-cols-3 [&_label]:min-w-0";
const availability = ["check_retailer", "in_stock", "low_stock", "preorder", "out_of_stock"];
const label = (key: string) => key.replaceAll("_", " ");
const base = {
  id: "", slug: "", name: "", brand: "", category: "", model: "", description: "", image_url: "",
  variant: "Standard", sponsored_label: "", is_published: false, is_test_data: false, offer_count: 0,
};

function OfferFields({ offer }: { offer?: ShopOffer }) {
  return (
    <div className={grid}>
      <label>Price in INR
        <input className={input} required type="number" min="1" max="2147483647" name="price_inr" defaultValue={offer?.price_inr} />
      </label>
      <label>Stock
        <select className={input} name="availability_status" defaultValue={offer?.availability_status}>
          {availability.map(key => <option key={key} value={key}>{label(key)}</option>)}
        </select>
      </label>
      <label>Retailer product URL
        <input className={input} required type="url" name="retailer_product_url" maxLength={512} defaultValue={offer?.retailer_product_url} />
      </label>
      <label>Approved affiliate URL
        <input className={input} type="url" name="affiliate_url" maxLength={512} defaultValue={offer?.affiliate_url} />
      </label>
      <label>Shipping information
        <input className={input} name="shipping_info" maxLength={240} defaultValue={offer?.shipping_info} />
      </label>
      {offer && <label>Offer status
        <select className={input} name="offer_status" defaultValue={offer.offer_status}>
          {["pending_review", "published", "paused", "broken", "expired"].map(key => (
            <option key={key} value={key}>{label(key)}</option>
          ))}
        </select>
      </label>}
    </div>
  );
}

export function PitShopCatalog({ retailers, owner, refresh, onNotify }: Props) {
  const [categories, setCategories] = useState<ShopCategory[]>([]);
  const [products, setProducts] = useState<ShopProduct[]>([]);
  const [offers, setOffers] = useState<ShopOffer[]>([]);
  const [draft, setDraft] = useState<ShopProduct>(base);
  const [key, setKey] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const category = categories.find(c => c.key === key);

  useEffect(() => {
    let active = true;
    const delay = setTimeout(() => {
      Promise.all([shopAdmin.categories(), shopAdmin.products(query.trim(), offset)])
        .then(([cats, items]) => {
          if (!active) return;
          setCategories(cats);
          setProducts(items);
          setError("");
        }).catch(e => active && setError(e.message));
    }, 160);
    return () => { active = false; clearTimeout(delay); };
  }, [query, offset, revision]);

  useEffect(() => {
    let active = true;
    setOffers([]);
    if (draft.id) shopAdmin.offers(draft.id).then(items => active && setOffers(items)).catch(e => active && setError(e.message));
    return () => { active = false; };
  }, [draft.id, revision]);

  async function run(operation: () => Promise<string>) {
    setBusy(true);
    try {
      const result = await operation();
      await refresh();
      setRevision(n => n + 1);
      onNotify("ok", result);
    } catch (e) {
      onNotify("err", e instanceof Error ? e.message : "Could not update the catalogue.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="min-w-0 space-y-4 text-sm text-asrt-muted">
      <h2 className="font-display text-2xl font-bold uppercase text-white">Pit Shop catalogue</h2>
      <p>Publish the product and at least one offer from an active retailer to list it. Test entries stay private.</p>
      {error && <p role="alert" className="text-amber-300">{error}</p>}
      {owner && <details className="border border-white/15 p-4">
        <summary className="cursor-pointer font-semibold text-white">Manage categories</summary>
        <form className="mt-4 space-y-3" key={key || "new"} onSubmit={event => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          const value = String(data.get("label") || "").trim();
          const id = key || value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
          if (!id || (!key && categories.some(c => c.key === id))) {
            onNotify("err", "Choose a new category name or select the existing category.");
            return;
          }
          if (!data.has("enabled") && !window.confirm("Hide this category and its products from visitors?")) return;
          void run(async () => {
            await shopAdmin.saveCategory(id, { label: value, note: data.get("note"), is_enabled: data.has("enabled") });
            setKey(id);
            return "Category saved.";
          });
        }}>
          <div className={grid}>
            <label>Category
              <select className={input} value={key} onChange={e => setKey(e.target.value)}>
                <option value="">New category</option>
                {categories.map(c => <option value={c.key} key={c.key}>{c.label} · {c.key}</option>)}
              </select>
            </label>
            <label>Display name<input className={input} name="label" required maxLength={80} defaultValue={category?.label} /></label>
            <label>Description<input className={input} name="note" maxLength={240} defaultValue={category?.note} /></label>
          </div>
          <label className="flex items-center gap-2"><input type="checkbox" name="enabled" defaultChecked={category?.is_enabled ?? true} /> Show category and products</label>
          <button className={button} disabled={busy}>Save category</button>
        </form>
      </details>}
      <div className="grid gap-3 sm:grid-cols-2">
        <label>Search name, model or brand
          <input className={input} type="search" maxLength={120} value={query} onChange={e => {
            setQuery(e.target.value); setOffset(0);
          }} />
        </label>
        <label className="min-w-0">Choose a product
          <select className={input} value={draft.id} onChange={e => setDraft(products.find(p => p.id === e.target.value) || base)}>
            <option value="">New manual listing</option>
            {draft.id && !products.some(p => p.id === draft.id) && <option value={draft.id}>{draft.name}</option>}
            {products.map(p => <option key={p.id} value={p.id}>{p.name} · {p.variant} · {p.is_published ? "Published" : "Draft"}{p.is_test_data ? " · Test" : ""}</option>)}
          </select>
        </label>
      </div>
      {!!(offset || products.length === 200) && <div className="flex gap-2">
        <button type="button" className={button} disabled={!offset} onClick={() => setOffset(offset - 200)}>Previous products</button>
        <button type="button" className={button} disabled={products.length < 200} onClick={() => setOffset(offset + 200)}>More products</button>
      </div>}
      <form key={draft.id || "new-product"} className="space-y-4 border border-white/15 p-4" onSubmit={event => {
        event.preventDefault();
        const form = event.currentTarget;
        const data = new FormData(form);
        const { name, brand, model, variant, category, description, image_url, sponsored_label } = draft;
        if (draft.id && draft.is_published && !window.confirm("Publish these product details to visitors?")) return;
        void run(async () => {
          if (draft.id) {
            await shopAdmin.saveProduct(draft.id, { name, brand, model, variant, category, description, image_url, sponsored_label, is_published: draft.is_published });
            return draft.is_published ? "Product published. Check the retailer offer status below." : "Product saved as a draft.";
          }
          const result = await adminApi.executeImport(String(data.get("retailer_id")), {
            adapter_type: "manual", auto_publish: false,
            raw_content: JSON.stringify([{ ...Object.fromEntries(data), name, brand, model, variant, category, description, image_url }]),
          });
          form.reset();
          setDraft(base);
          setQuery("");
          setOffset(0);
          return result.queued_for_review ? "Saved for matching review." : result.offers_created ? "Listing saved. Select the product to review and publish it." : "Existing retailer offer updated.";
        });
      }}>
        <div className={grid}>
          {([["name", "Product name", 220], ["brand", "Brand", 100], ["model", "Model", 120], ["variant", "Variant", 140], ["image_url", "Licensed image URL", 512]] as const)
            .map(([field, title, limit]) => <label key={field}>{title}
              <input className={input} maxLength={limit} type={field === "image_url" ? "url" : "text"} required={field !== "image_url"}
                value={draft[field]} onChange={e => setDraft({ ...draft, [field]: e.target.value })} />
            </label>)}
          <label>Category
            <select className={input} required value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>
              <option value="">Choose a category</option>
              {draft.category && !categories.some(c => c.key === draft.category) && <option value={draft.category}>{draft.category}</option>}
              {categories.map(c => <option key={c.key} value={c.key}>{c.label}{c.is_enabled ? "" : " · Hidden"}</option>)}
            </select>
          </label>
        </div>
        <label className="block">Description
          <textarea className={input} maxLength={4000} value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })} />
        </label>
        {draft.id ? <>
          <label className="block">Sponsorship disclosure
            <input className={input} value={draft.sponsored_label} maxLength={120} onChange={e => setDraft({ ...draft, sponsored_label: e.target.value })} />
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={draft.is_published} onChange={e => setDraft({ ...draft, is_published: e.target.checked })} /> Publish product
          </label>
        </> : <>
          <div className={grid}>
            <label>Retailer
              <select className={input} name="retailer_id" required>
                <option value="">Select a retailer</option>
                {retailers.map(r => <option key={r.id} value={r.id}>{r.name}{r.is_test_data && " · Test"}</option>)}
              </select>
            </label>
            <label>Retailer product ID
              <input name="external_product_id" required className={input} maxLength={160} />
            </label>
          </div>
          <OfferFields />
          <p>Only add approved listings. Reusing a retailer product ID updates the existing offer, including a published price.</p>
        </>}
        <DraftPreview>
          <ProductHeader product={{ ...draft, category_label: categories.find(c => c.key === draft.category)?.label || draft.category, min_price_inr: null }} />
        </DraftPreview>
        <button className={button} disabled={busy || (!draft.id && !retailers.length)}>
          {draft.id ? "Save product" : "Save manual listing"}
        </button>
        {!retailers.length && <p>Add a retailer in Pit Shop Retailers first.</p>}
      </form>
      {offers.map(o => <form key={o.id + revision} className="space-y-3 border border-white/15 p-4" onSubmit={event => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        if (data.get("offer_status") === "published" && !window.confirm("Publish this retailer offer?")) return;
        void run(async () => {
          const fields: Record<string, unknown> = { ...Object.fromEntries(data), verified_now: data.has("verified_now") };
          if (!fields.verified_now && (Number(fields.price_inr) !== o.price_inr || fields.availability_status !== o.availability_status)) {
            throw new Error("Confirm you verified the price and stock with the retailer.");
          }
          await shopAdmin.saveOffer(o.id, fields);
          return "Offer updated.";
        });
      }}>
        <p><strong className="text-white">{o.retailer_name} · {o.retailer_title}</strong> · {label(o.source_type)} · {new Date(o.last_synced_at).toLocaleString()}{o.is_stale && " · Price unavailable"}</p>
        <OfferFields offer={o} />
        <label className="flex items-center gap-2">
          <input type="checkbox" name="verified_now" /> I verified the price and stock now. Switch this offer to manual updates.
        </label>
        <button className={button} disabled={busy}>Save offer</button>
      </form>)}
    </section>
  );
}
