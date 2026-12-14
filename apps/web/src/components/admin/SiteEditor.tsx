"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { HomePageRenderer } from "@/components/home/HomePageRenderer";
import { SimShepherdsClient } from "@/components/public/SimShepherdsClient";
import { Footer } from "@/components/layout/Footer";
import { Navbar } from "@/components/layout/Navbar";
import { adminRequest } from "@/lib/admin-api";
import type { HomePagePayload } from "@/types/platform";
import { DraftPreview, ImageField, RevisionTools, primary, type Notify } from "./EditorialTools";

interface Copy {
  copy: Record<string,string>;
  visible: Record<string,boolean>;
  navigation: Record<string, {label:string; sort_order:number; is_visible:boolean}>;
  email: string|null; logo_url: string; tagline: string; copyright_text: string;
}
const groups = [
  ["Hero and actions","headline","subheadline","race_label","explore_label","division_label","invite_label"],
  ["About ASRT","heading","lead","mission","vision"],
  ["Sim Shepherds","description","activities","divisions","eligibility","team_visual_url"],
  ["Community invitation","community_heading","community_description"],
];
const cards = { drivers:"Drivers", network:"ASRT Network", team:"Sim Shepherds", racing:"Racing & Events",
  shop:"Pit Shop", acc:"ACC", lmu:"LMU", iracing:"iRacing", ac:"Assetto Corsa" };
const label = (name:string) => name.replaceAll("_"," ");

function previewPayload(data: HomePagePayload, draft: Copy): HomePagePayload {
  const {copy, visible} = draft;
  const sections = data.page.sections.map(s => {
    const content = {...s.content_json};
    for (const [key,value] of Object.entries(copy)) {
      const target = key.startsWith("community_") ? "community_invitation"
        : groups[0].includes(key) ? "hero" : groups[2].includes(key) ? "sim_shepherds" : "asrt_intro";
      if (s.section_key === target) content[key.replace(/^community_/, "")] = value;
    }
    if (s.section_key === "hero") {
      for (const flag of ["member_count","sim_cards","destinations"]) content[flag] = visible[flag];
    }
    return {...s, content_json:content, is_visible:visible[s.section_key] ?? s.is_visible};
  });
  const brand = {...data.brand, tagline:draft.tagline, copyright_text:draft.copyright_text, logo_url:draft.logo_url,
    public_contact_json:{...data.brand.public_contact_json,approved_public_email:draft.email || ""}};
  const navigation = Object.entries(draft.navigation).map(([href, item]) =>
    ({...item, href, id:href, location:"header",open_in_new_tab:false})).sort((a,b) => a.sort_order-b.sort_order);
  return {...data, brand, navigation, page:{...data.page, sections}};
}

export function SiteEditor({ onNotify }: {onNotify:Notify}) {
  const router = useRouter();
  const [draft,setDraft] = useState<Copy | null>(null);
  const [data,setData] = useState<HomePagePayload | null>(null);
  const [saving,setSaving] = useState(false);
  const [revision,setRevision] = useState(0);
  const [division,setDivision] = useState(false);
  const [error,setError] = useState("");
  useEffect(() => {
    let current = true;
    Promise.all([adminRequest<Copy>("/admin/studio/site"),adminRequest<HomePagePayload>("/public/home")])
      .then(([live,home]) => { if (current) {setDraft(d => d ?? live); setData(home);} })
      .catch(e => { if(current) setError(e.message); });
    return () => { current=false; };
  },[]);
  if (error) return <p role="alert" className="text-red-300">{error}</p>;
  if (!draft || !data) return <p role="status">Loading site editor…</p>;
  const preview = previewPayload(data,draft);
  function update(key:string,value:string) {
    setDraft(d => d && ({...d,copy:{...d.copy,[key]:value}}));
  }
  function field(key:string) {
    const value = draft?.copy[key] || "";
    if (key.endsWith("_image") || key.endsWith("_url")) return <ImageField key={key}
      label={label(key)} value={value} change={url => update(key,url)} onNotify={onNotify} />;
    return <label key={key} className="capitalize">{label(key)}
      {key.endsWith("_label") || key === "headline" ?
        <input maxLength={100} className="asrt-input mt-1" value={value} onChange={e => update(key,e.target.value)} /> :
        <textarea rows={3} maxLength={2500} className="asrt-input mt-1" value={value} onChange={e => update(key,e.target.value)} />}
    </label>;
  }
  return <form className="grid gap-3 text-sm" onSubmit={async e => {
    e.preventDefault();
    if (!window.confirm("Publish the current homepage, division, header and footer edits?")) return;
    setSaving(true);
    try {
      const result = await adminRequest<{version:number}>("/admin/studio/site", {method:"PUT",body:JSON.stringify(draft)});
      onNotify("ok","Published site version " + result.version + ".");
      setRevision(n => n+1);
      router.refresh();
    } catch (e) { onNotify("err", e instanceof Error ? e.message : "Publish failed."); }
    finally { setSaving(false); }
  }}>
    <h3 className="font-display text-2xl font-bold uppercase">Site editor</h3>
    <p className="text-asrt-muted">Changes stay in the editor until you publish. Use Banner Studio below to crop and publish hero images.</p>
    <details className="border border-white/10 p-4"><summary className="cursor-pointer">Section visibility</summary>
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        {Object.entries(draft.visible).map(([k,v]) => <label key={k} className="capitalize">
          <input type="checkbox" checked={v} onChange={() => setDraft({...draft,visible:{...draft.visible,[k]:!v}})} /> {label(k)}
        </label>)}
      </div>
    </details>
    {groups.map(([name,...keys]) => <details key={name} className="border border-white/10 p-4">
      <summary className="cursor-pointer">{name}</summary>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">{keys.map(field)}</div>
    </details>)}
    <details className="border border-white/10 p-4">
      <summary className="cursor-pointer">Destinations and simulator cards</summary>
      <p className="my-3 text-asrt-muted">Empty fields use the original text or image. Pit Shop appears here when current offers are available.</p>
      {Object.entries(cards).map(([key,name]) => <fieldset key={key} className="mb-4 grid gap-3 border-t border-white/10 pt-3 md:grid-cols-3">
        <legend className="pr-3 text-asrt-goldLight">{name}</legend>
        {["label","summary","image"].map(suffix => field(key+"_"+suffix))}
      </fieldset>)}
    </details>
    <details className="border border-white/10 p-4">
      <summary className="cursor-pointer">Header, footer and brand</summary>
      <div className="my-4 grid gap-3 sm:grid-cols-2">
        {(["tagline","copyright_text","email"] as const).map(key => <label key={key} className="capitalize">
          {key==="email" ? "Public contact email" : label(key)}
          <input type={key==="email" ? "email" : "text"} value={draft[key] || ""} className="asrt-input mt-1"
            onChange={e => setDraft({...draft,[key]:key==="email" ? e.target.value || null : e.target.value})}/>
        </label>)}
        <ImageField label="Approved logo" value={draft.logo_url} change={url => setDraft(d => d && ({...d, logo_url:url}))} onNotify={onNotify} />
      </div>
      <p className="mb-3 text-asrt-muted">Navigation labels and order within each group</p>
      {Object.entries(draft.navigation).map(([href,n]) => {
        const change = (patch: Partial<typeof n>) => setDraft({...draft,navigation:{...draft.navigation,[href]:{...n,...patch}}});
        return <div className="mb-2 grid items-center gap-2 sm:grid-cols-[1fr_2fr_5rem]" key={href}>
          <label><input type="checkbox" checked={n.is_visible} onChange={() => change({is_visible:!n.is_visible})} /> {href}</label>
          <input aria-label={href+" label"} className="asrt-input" required maxLength={32} value={n.label} onChange={e => change({label:e.target.value})} />
          <input aria-label={href+" order"} type="number" min="0" max="1000" className="asrt-input" value={n.sort_order} onChange={e => change({sort_order:Number(e.target.value)})} />
        </div>;
      })}
    </details>
    <label>Preview page <select className="bg-asrt-surface p-2" value={division ? "team" : "home"} onChange={e => setDivision(e.target.value==="team")}>
      <option value="home">Homepage</option><option value="team">Sim Shepherds</option>
    </select></label>
    <DraftPreview>
      <Navbar brand={preview.brand} navigation={preview.navigation} pitShopFeatured={!!preview.verified_stats.pit_shop_has_current_offers} />
      {division ? <SimShepherdsClient home={preview} /> : <HomePageRenderer payload={preview} />}
      <Footer brand={preview.brand} />
    </DraftPreview>
    <RevisionTools key={revision} resource="site" content={draft} restore={setDraft} onNotify={onNotify}/>
    <div><button type="submit" className={primary} disabled={saving}>{saving ? "Publishing…" : "Publish site changes"}</button></div>
  </form>;
}

