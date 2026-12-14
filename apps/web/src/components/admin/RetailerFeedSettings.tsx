"use client";

import { useState } from "react";
import { adminApi, type AdminRetailerItem } from "@/lib/admin-api";

type Feed = NonNullable<AdminRetailerItem["integration"]> & {
  auto_refresh?: boolean;
  last_attempt_at?: string | null;
};

type Props = {
  retailer: AdminRetailerItem;
  owner: boolean;
  onNotify: (kind: "ok" | "err", message: string) => void;
  refresh: () => Promise<void>;
};

const field = "mt-1 block min-h-11 w-full min-w-0 border border-white/20 bg-black/70 px-3 py-2 text-sm text-white";
const timestamp = (value?: string | null) => value ? new Date(value).toLocaleString() : "Never";

export function RetailerFeedSettings({ retailer, owner, refresh, onNotify }: Props) {
  const feed = retailer.integration as Feed | null;
  const [auto, setAuto] = useState(Boolean(feed?.auto_refresh));
  const [busy, setBusy] = useState(false);

  return (
    <form className="space-y-4 text-sm text-asrt-muted" onSubmit={async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = new FormData(form);
      const key = String(data.get("credential") || "").trim();
      const clear = data.has("clear");
      setBusy(true);
      try {
        const mapping = JSON.parse(String(data.get("mapping") || "{}"));
        if (!mapping || typeof mapping !== "object" || Array.isArray(mapping)
            || Object.values(mapping).some(value => typeof value !== "string")) {
          throw new Error("Field mapping must be a JSON object with text values.");
        }
        if (clear && key) throw new Error("Either replace the credential or clear it.");
        const result = await adminApi.upsertIntegration(retailer.id, {
          adapter_type: data.get("adapter"),
          affiliate_url_template: String(data.get("affiliate") || "").trim(),
          affiliate_params: feed?.affiliate_params ?? {},
          api_credentials: key ? { [String(data.get("credential_type"))]: key } : undefined,
          clear_credentials: clear,
          feed_url: String(data.get("url") || "").trim(),
          sync_interval_minutes: Number(data.get("interval")),
          auto_refresh: auto,
          is_enabled: true,
          field_mapping: mapping,
        });
        (form.elements.namedItem("credential") as HTMLInputElement).value = "";
        (form.elements.namedItem("clear") as HTMLInputElement).checked = false;
        await refresh();
        onNotify("ok", `Saved ${result.name}. ${auto ? "Refresh is due on the next worker cycle." : "Automatic refresh is off."}`);
      } catch (e) {
        onNotify("err", e instanceof Error ? e.message : "Could not save this feed.");
      } finally {
        setBusy(false);
      }
    }}>
      <div className="border-l-2 border-asrt-gold px-3">
        <strong className="text-white">{retailer.name} · {feed?.last_sync_status || "No imports yet"}</strong>
        <p>Last successful import {timestamp(feed?.last_synced_at)} · Last scheduled attempt {timestamp(feed?.last_attempt_at)}</p>
        {feed?.last_sync_error && <p className="text-amber-300">{feed.last_sync_error}</p>}
      </div>
      {owner && <fieldset className="space-y-3" disabled={busy}>
        <legend className="mb-2 font-semibold text-white">Approved feed connection</legend>
        <div className="grid gap-3 md:grid-cols-2">
          <label>HTTPS feed URL
            <input className={field} type="url" name="url" maxLength={512} required={auto}
              defaultValue={feed?.feed_url} placeholder="HTTPS URL without query parameters" />
          </label>
          <label>Remote format
            <select className={field} name="adapter" defaultValue={feed?.adapter_type || "json_feed"}>
              <option value="json_feed">JSON</option>
              <option value="authorized_api">Authorised JSON API</option>
              <option value="csv_feed">CSV</option>
              <option value="xml_feed">XML</option>
              <option value="manual">Manual only</option>
            </select>
          </label>
          <label>Credential type
            <select className={field} name="credential_type">
              <option value="api_key">X-API-Key</option>
              <option value="bearer_token">Bearer token</option>
            </select>
          </label>
          <label>{feed?.has_credentials ? "Replace encrypted credential" : "Optional credential"}
            <input type="password" name="credential" autoComplete="new-password" className={field} />
          </label>
          <label>Approved affiliate template
            <input name="affiliate" className={field} defaultValue={feed?.affiliate_url_template} placeholder="{url}?ref=…" />
          </label>
          <label>Refresh interval in minutes
            <input name="interval" className={field} type="number" min="15" max="10080" required defaultValue={feed?.sync_interval_minutes || 360} />
          </label>
        </div>
        <label className="block">Field mapping in JSON
          <input className={field} name="mapping" defaultValue={JSON.stringify(feed?.field_mapping || {})} />
        </label>
        <label className="flex items-center gap-2">
          <input name="clear" type="checkbox" disabled={!feed?.has_credentials} /> Clear stored credential
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)} /> Enable automatic refresh for this authorised feed
        </label>
        <p className="text-xs leading-relaxed">Use a complete product feed up to 500 KB and 1,000 items. The worker updates existing offers and saves new products as drafts. Failed refreshes and missing rows hide the affected prices until verified again. Paused retailers are skipped.</p>
        <button className="min-h-11 border border-white/20 px-4 py-2 font-mono text-xs uppercase text-white hover:border-asrt-gold">
          {busy ? "Saving…" : "Save feed settings"}
        </button>
      </fieldset>}
    </form>
  );
}
