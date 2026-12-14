"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Calendar, Flag, Trophy } from "lucide-react";

import { PUBLIC_API_BASE } from "@/lib/api";
import { getDriverPortalEventUrl } from "@/lib/driver-api";
import { RACING_EVENT_ELIGIBILITY_LABELS, type RacingEventCard } from "@/types/platform";

export function RacingHubClient() {
  const [events, setEvents] = useState<RacingEventCard[]>([]);
  const [simFilter, setSimFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function loadRaces() {
      setLoading(true);
      setLoadError(false);
      try {
        const response = await fetch(`${PUBLIC_API_BASE}/public/racing/events`, { signal: controller.signal });
        if (!response.ok) throw new Error("Race calendar request failed.");
        const data = await response.json();
        if (!Array.isArray(data)) throw new Error("Race calendar response was invalid.");
        setEvents(data);
      } catch {
        if (!controller.signal.aborted) setLoadError(true);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadRaces();
    return () => controller.abort();
  }, [loadAttempt]);

  const filtered =
    simFilter === "all" ? events : events.filter((e) => e.simulator.toLowerCase() === simFilter);

  return (
    <div className="min-h-screen bg-asrt-bg">
      <section className="relative overflow-hidden border-b border-white/[0.08] py-20 lg:py-24">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0">
          <img
            src="/images/asrt-racing-grid.jpg"
            alt=""
            className="h-full w-full object-cover object-center opacity-45"
          />
          <div className="absolute inset-0 bg-gradient-to-r from-[#07080A] via-[#07080A]/82 to-[#07080A]/50" />
          <div className="absolute inset-0 bg-gradient-to-t from-[#07080A] via-transparent to-[#07080A]/60" />
        </div>
        <div className="relative z-10 mx-auto max-w-7xl px-5 sm:px-8">
          <div className="mb-4 inline-flex items-center gap-3 text-[11px] font-semibold uppercase tracking-[0.26em] text-asrt-goldLight">
            <span className="h-[1px] w-7 bg-asrt-gold" />
            <span>Track Operations &amp; Championships</span>
          </div>
          <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <h1 className="asrt-display-section text-5xl sm:text-6xl">
                Racing &amp; Events
              </h1>
              <p className="asrt-lead mt-4">
                Official ASRT championships, endurance events, driver entry lists, race briefings,
                and verified race results.
              </p>
            </div>
            <Link
              href="/drivers/portal"
              className="asrt-panel-chamfer inline-flex items-center gap-2 bg-asrt-accent px-5 py-3 font-mono text-xs font-semibold uppercase tracking-wider text-white hover:bg-asrt-accentHover"
            >
              <span>Manage My Registrations</span>
              <ArrowRight className="h-4 w-4" />
            </Link>
          </div>
        </div>
      </section>

      <section className="py-14 lg:py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] pb-6">
            <h2 className="font-display text-3xl font-bold uppercase text-white">
              Published Events{!loading && !loadError && ` (${filtered.length})`}
            </h2>
            <div className="flex flex-wrap gap-1.5">
              {["all", "acc", "lmu", "iracing", "ac"].map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setSimFilter(k)}
                  className={`border px-3 py-1.5 font-mono text-[11px] uppercase transition-colors ${
                    simFilter === k
                      ? "border-asrt-gold/70 bg-asrt-gold/15 text-white"
                      : "border-white/10 bg-asrt-surface text-asrt-muted hover:border-white/25 hover:text-white"
                  }`}
                >
                  {k === "all" ? "All Sims" : k.toUpperCase()}
                </button>
              ))}
            </div>
          </div>

          {loading ? (
            <p className="mt-10 font-mono text-xs uppercase text-asrt-muted">Loading events...</p>
          ) : loadError ? (
            <div className="asrt-panel mt-10 p-10 text-center">
              <p role="alert" className="text-sm text-asrt-muted">The race calendar could not load.</p>
              <button
                type="button"
                onClick={() => setLoadAttempt((attempt) => attempt + 1)}
                className="mt-4 text-sm text-white underline"
              >
                Try again
              </button>
            </div>
          ) : filtered.length > 0 ? (
            <div className="mt-8 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {filtered.map((evt) => (
                <Link
                  key={evt.id}
                  href={`/racing/${evt.slug}`}
                  className="asrt-panel asrt-panel-chamfer asrt-card-hover group flex flex-col justify-between p-6"
                >
                  <div>
                    <div className="flex items-center justify-between font-mono text-[10px] uppercase">
                      <span className="text-asrt-accent">{evt.simulator.toUpperCase()}</span>
                      <span className="border border-white/15 px-2 py-0.5 text-white">
                        {evt.status.replace("_", " ")}
                      </span>
                    </div>
                    <h3 className="mt-3 font-display text-2xl font-bold uppercase text-white group-hover:text-asrt-accent">
                      {evt.title}
                    </h3>
                    <p className="mt-1 text-xs text-asrt-muted">
                      {evt.track_name || "Track TBA"} · {evt.car_class || "Open Class"}
                    </p>
                    <p className="mt-2 text-xs text-asrt-muted">
                      Registration · {RACING_EVENT_ELIGIBILITY_LABELS[evt.eligibility ?? "driver"]}
                    </p>
                    {evt.starts_at && (
                      <p className="mt-3 inline-flex items-center gap-1.5 font-mono text-[11px] text-asrt-text">
                        <Calendar className="h-3.5 w-3.5 text-asrt-accent" />
                        <span>{new Date(evt.starts_at).toLocaleString()}</span>
                      </p>
                    )}
                  </div>
                  <div className="mt-5 flex items-center justify-between border-t border-white/[0.06] pt-3 font-mono text-[11px] uppercase text-asrt-muted group-hover:text-white">
                    <span>Event Briefing &amp; Results</span>
                    <ArrowRight className="h-3.5 w-3.5 text-asrt-accent" />
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <div className="asrt-panel mt-10 p-10 text-center">
              <Flag className="mx-auto h-10 w-10 text-asrt-accent/70" />
              <h3 className="mt-4 font-display text-3xl font-bold uppercase text-white">
                {events.length > 0 ? "No events for this simulator" : "No races on the calendar yet"}
              </h3>
              {events.length > 0 && (
                <button type="button" onClick={() => setSimFilter("all")} className="mt-4 text-sm text-white underline">
                  Show events for all simulators
                </button>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export interface EventDetailPayload {
  id: string;
  slug: string;
  title: string;
  championship_name: string | null;
  simulator: string;
  track_name: string;
  car_class: string;
  status: string;
  eligibility: RacingEventCard["eligibility"];
  starts_at: string | null;
  ends_at?: string | null;
  registration_opens_at?: string | null;
  registration_closes_at?: string | null;
  max_entries: number | null;
  briefing_markdown: string;
  entries: {
    driver_name: string;
    driver_slug: string | null;
    car_number: string | null;
    car_model: string | null;
    team_name: string | null;
    status: string;
  }[];
  results: {
    position: number;
    driver_name: string;
    laps_completed: number;
    points_awarded: number;
    status_flag: string;
    verified: boolean;
  }[];
}

export function RacingEventDetailClient({ slug }: { slug: string }) {
  const [evt, setEvt] = useState<EventDetailPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function loadRace() {
      setLoading(true);
      setLoadError(false);
      try {
        const response = await fetch(`${PUBLIC_API_BASE}/public/racing/events/${encodeURIComponent(slug)}`, {
          signal: controller.signal,
        });
        if (!response.ok && response.status !== 404) throw new Error("Race briefing request failed.");
        setEvt(response.ok ? await response.json() : null);
      } catch {
        if (!controller.signal.aborted) setLoadError(true);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadRace();
    return () => controller.abort();
  }, [slug, loadAttempt]);

  if (loading) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase text-asrt-muted">
        Loading Event Briefing...
      </div>
    );
  }
  if (!evt || loadError) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center">
        <p className="font-display text-3xl font-bold uppercase text-white">
          {loadError ? "The race briefing could not load" : "Event not found"}
        </p>
        {loadError && (
          <button
            type="button"
            onClick={() => setLoadAttempt((attempt) => attempt + 1)}
            className="mx-auto mt-4 block text-sm text-white underline"
          >
            Try again
          </button>
        )}
        <Link href="/racing" className="mt-4 inline-flex items-center gap-2 text-xs text-asrt-accent">
          <ArrowLeft className="h-4 w-4" /> Back to Racing Centre
        </Link>
      </div>
    );
  }

  return <RaceView evt={evt} />;
}

export function RaceView({ evt }: { evt: EventDetailPayload }) {
  const scheduleTimes = [
    { label: "Registration opens", time: evt.registration_opens_at },
    { label: "Registration closes", time: evt.registration_closes_at },
    { label: "Race ends", time: evt.ends_at },
  ].filter(({ time }) => time);
  const waitlistCount = evt.entries.filter((entry) => entry.status === "waitlist").length;

  return (
    <div className="min-h-screen bg-asrt-bg py-12 lg:py-16">
      <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
        <Link
          href="/racing"
          className="inline-flex items-center gap-2 font-mono text-xs uppercase text-asrt-muted hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Back to Racing Centre</span>
        </Link>

        <section className="asrt-panel asrt-panel-chamfer mt-6 p-8">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <p className="font-mono text-xs uppercase text-asrt-accent">
                {evt.simulator.toUpperCase()} · {evt.status.replace("_", " ")}
              </p>
              <h1 className="mt-2 font-display text-4xl font-extrabold uppercase text-white sm:text-5xl">
                {evt.title}
              </h1>
              <p className="mt-2 text-sm text-asrt-muted">
                {evt.track_name || "Track TBA"} · {evt.car_class || "Open Class"}
                {evt.starts_at ? ` · ${new Date(evt.starts_at).toLocaleString(undefined, { timeZoneName: "short" })}` : ""}
              </p>
            </div>
            {evt.status === "registration_open" && (
              <Link
                href={getDriverPortalEventUrl(evt.id)}
                className="asrt-panel-chamfer bg-asrt-accent px-5 py-3 font-mono text-xs font-semibold uppercase text-white"
              >
                Register for this race
              </Link>
            )}
          </div>

          <dl className="mt-6 grid gap-4 border-t border-white/[0.08] pt-5 sm:grid-cols-3">
            <div>
              <dt className="text-xs text-asrt-muted">Registration eligibility</dt>
              <dd className="mt-1 text-sm text-white">{RACING_EVENT_ELIGIBILITY_LABELS[evt.eligibility ?? "driver"]}</dd>
            </div>
            {scheduleTimes.map(({ label, time }) => time && (
              <div key={label}>
                <dt className="text-xs text-asrt-muted">{label}</dt>
                <dd className="mt-1 text-sm text-white">
                  <time dateTime={time}>{new Date(time).toLocaleString(undefined, { timeZoneName: "short" })}</time>
                </dd>
              </div>
            ))}
          </dl>

          {evt.briefing_markdown && (
            <div className="mt-6 border-t border-white/[0.08] pt-6 text-sm leading-relaxed text-asrt-text whitespace-pre-line">
              {evt.briefing_markdown}
            </div>
          )}
        </section>

        <div className="mt-8 grid gap-6 lg:grid-cols-2">
          <section className="asrt-panel p-6">
            <h2 className="font-display text-2xl font-bold uppercase text-white">
              Entry List ({evt.entries.length - waitlistCount}
              {evt.max_entries ? ` / ${evt.max_entries}` : ""})
            </h2>
            {waitlistCount > 0 && (
              <p className="mt-1 text-xs text-amber-300">{waitlistCount} on the waitlist</p>
            )}
            {evt.entries.length > 0 ? (
              <ul className="mt-4 divide-y divide-white/[0.06] text-xs">
                {evt.entries.map((en, idx) => (
                  <li key={idx} className="flex items-center justify-between py-2.5">
                    <span className="font-semibold text-white">
                      {en.car_number ? `#${en.car_number} ` : ""}
                      {en.driver_name}
                    </span>
                    <span className="text-right font-mono text-asrt-muted">
                      {en.car_model || (en.status === "waitlist" ? "Waitlisted" : en.status)}
                      {en.car_model && en.status === "waitlist" && " · Waitlisted"}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-3 text-xs text-asrt-muted">No entries registered yet.</p>
            )}
          </section>

          <section className="asrt-panel p-6">
            <h2 className="flex items-center gap-2 font-display text-2xl font-bold uppercase text-white">
              <Trophy className="h-5 w-5 text-asrt-accent" />
              <span>Verified Results ({evt.results.length})</span>
            </h2>
            {evt.results.length > 0 ? (
              <ul className="mt-4 divide-y divide-white/[0.06] text-xs">
                {evt.results.map((r, idx) => (
                  <li key={idx} className="flex items-center justify-between py-2.5">
                    <span className="font-semibold text-white">
                      P{r.position} · {r.driver_name}
                    </span>
                    <span className="font-mono text-asrt-accent">
                      {r.points_awarded} pts · {r.laps_completed} laps
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-3 text-xs text-asrt-muted">
                Verified results will appear here once recorded by ASRT stewards.
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
