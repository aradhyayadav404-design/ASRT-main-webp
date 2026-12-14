"use client";

import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  adminApi,
  adminRequest,
  type AdminRacingEvent,
  type AdminRacingEventEntry,
  type AdminRacingEventInput,
  type AdminRacingEventStatus,
} from "@/lib/admin-api";
import { DraftPreview, RevisionTools } from "./EditorialTools";
import { RaceView } from "@/components/public/RacingHubClient";
import { RACING_EVENT_ELIGIBILITY_LABELS, type RacingEventEligibility } from "@/types/platform";

type Notify = (type: "ok" | "err", text: string) => void;

const STATUS_LABELS: Record<AdminRacingEventStatus, string> = {
  draft: "Draft",
  scheduled: "Automatic schedule",
  upcoming: "Upcoming",
  registration_open: "Registration open",
  live: "Live",
  completed: "Completed",
  cancelled: "Cancelled",
};

const MANUAL_STATUSES = [
  "draft",
  "upcoming",
  "registration_open",
  "live",
  "completed",
  "cancelled",
] as const;

const ENTRY_STATUS_LABELS = new Map([
  ["registered", "Registered"],
  ["confirmed", "Confirmed"],
  ["waitlist", "Waitlist"],
  ["withdrawn", "Withdrawn"],
]);

const SIMULATOR_LABELS = {
  acc: "Assetto Corsa Competizione",
  lmu: "Le Mans Ultimate",
  iracing: "iRacing",
  ac: "Assetto Corsa",
  multi: "Multiple simulators",
};

const SCHEDULE_FIELDS = [
  { key: "registration_opens_at", label: "Registration opens", scheduledOnly: true },
  { key: "registration_closes_at", label: "Registration closes", scheduledOnly: true },
  { key: "starts_at", label: "Race starts", scheduledOnly: false },
  { key: "ends_at", label: "Race ends", scheduledOnly: false },
] as const;

type ScheduleField = (typeof SCHEDULE_FIELDS)[number]["key"];
type EventForm = Omit<AdminRacingEventInput, ScheduleField | "max_entries" | "championship_name"> &
  Record<ScheduleField | "max_entries" | "championship_name", string>;

const EMPTY_EVENT: EventForm = {
  title: "",
  simulator: "acc",
  track_name: "",
  championship_name: "",
  car_class: "",
  max_entries: "",
  briefing_markdown: "",
  status: "draft",
  eligibility: "driver",
  registration_opens_at: "",
  registration_closes_at: "",
  starts_at: "",
  ends_at: "",
  is_featured: true,
};

const INPUT_CLASS = "w-full border border-white/15 bg-black/70 px-3 py-2 text-sm text-white";
const LABEL_CLASS = "grid gap-1.5 text-sm font-medium text-white";
const SECONDARY_BUTTON_CLASS =
  "border border-white/15 px-3 py-2 font-mono text-xs uppercase text-asrt-muted hover:text-white disabled:opacity-40";

function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 19);
}

function toUtc(value: string): string | null {
  if (!value || Number.isNaN(Date.parse(value))) return null;
  return new Date(value).toISOString();
}

type RosterState =
  | { status: "loading" }
  | { status: "ready"; entries: AdminRacingEventEntry[] }
  | { status: "error"; message: string };

function EventRoster({ event, onNotify }: { event: AdminRacingEvent; onNotify: Notify }) {
  const [roster, setRoster] = useState<RosterState>({ status: "loading" });
  const [refreshCount, setRefreshCount] = useState(0);
  const [actionInProgress, setActionInProgress] = useState(false);
  const [reminderCount, setReminderCount] = useState<number | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const entries = await adminApi.listRacingEventEntries(event.id, controller.signal);
        if (!controller.signal.aborted) setRoster({ status: "ready", entries });
      } catch (error) {
        if (!controller.signal.aborted) {
          const message = error instanceof Error ? error.message : "Could not load entries.";
          setRoster({ status: "error", message });
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [event.id, refreshCount]);

  const groups = new Map<string, AdminRacingEventEntry[]>();
  for (const status of ENTRY_STATUS_LABELS.keys()) groups.set(status, []);
  if (roster.status === "ready") {
    for (const entry of roster.entries) {
      const group = groups.get(entry.status);
      if (group) group.push(entry);
      else groups.set(entry.status, [entry]);
    }
  }
  const status = event.effective_status || event.status;
  const upcoming = status === "upcoming" || status === "registration_open";
  const seatedCount = (groups.get("registered")?.length ?? 0) + (groups.get("confirmed")?.length ?? 0);
  const full = event.max_entries !== null && seatedCount >= event.max_entries;
  const canRemind = upcoming && seatedCount > 0 && !!event.starts_at && Date.parse(event.starts_at) > Date.now();

  function refreshRoster() {
    setRoster({ status: "loading" });
    setRefreshCount((count) => count + 1);
  }

  async function confirmEntry(entry: AdminRacingEventEntry) {
    if (actionInProgress) return;
    setActionInProgress(true);
    try {
      await adminApi.confirmRacingEventEntry(event.id, entry.id);
      onNotify("ok", `${entry.racing_name}'s entry for ${event.title} is confirmed.`);
      refreshRoster();
    } catch (error) {
      onNotify("err", error instanceof Error ? `${event.title} · ${error.message}` : "Could not confirm the entry.");
    } finally {
      setActionInProgress(false);
    }
  }

  async function remindDrivers() {
    if (actionInProgress || reminderCount !== null) return;
    if (!window.confirm(`Remind registered and confirmed drivers for ${event.title}? This includes email and Discord for those who opted in.`)) return;
    setActionInProgress(true);
    try {
      const { notified_count } = await adminApi.remindRacingEventDrivers(event.id);
      setReminderCount(notified_count);
      onNotify(
        "ok",
        notified_count
          ? `Sent ${notified_count} portal ${notified_count === 1 ? "reminder" : "reminders"} for ${event.title}.`
          : `There are no new drivers to remind for ${event.title}.`,
      );
    } catch (error) {
      onNotify("err", error instanceof Error ? `${event.title} · ${error.message}` : "Could not send the portal reminder.");
    } finally {
      setActionInProgress(false);
    }
  }

  return (
    <section aria-label={`Entries for ${event.title}`} className="space-y-3 border-t border-white/10 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h5 className="font-semibold text-white">Event entries</h5>
        <button
          type="button"
          disabled={roster.status === "loading" || actionInProgress}
          onClick={() => {
            setReminderCount(null);
            refreshRoster();
          }}
          className={SECONDARY_BUTTON_CLASS}
        >
          Refresh entries
        </button>
      </div>
      {canRemind && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <button
            type="button"
            disabled={actionInProgress || reminderCount !== null}
            onClick={() => void remindDrivers()}
            className={SECONDARY_BUTTON_CLASS}
          >
            {reminderCount === null ? "Send race reminder" : reminderCount > 0 ? "Reminder sent" : "No new recipients"}
          </button>
          <p className="text-xs text-asrt-muted">
            Seated drivers receive one portal reminder per race. The scheduler sends it during the final hour
            if you haven’t already. Email and Discord go to opted-in drivers only.
          </p>
        </div>
      )}
      {roster.status === "loading" && (
        <p role="status" className="text-sm text-asrt-muted">Loading entries…</p>
      )}
      {roster.status === "error" && <p role="alert" className="text-sm text-red-300">{roster.message}</p>}
      {roster.status === "ready" && (
        roster.entries.length === 0 ? (
          <p className="text-sm text-asrt-muted">No entries for this event yet.</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {Array.from(groups, ([entryStatus, entries]) => (
              <div key={entryStatus} className="min-w-0 border border-white/10 p-3">
                <h6 className="text-sm font-semibold text-white">
                  {ENTRY_STATUS_LABELS.get(entryStatus) ?? entryStatus} ({entries.length})
                </h6>
                {upcoming && full && entryStatus === "waitlist" && entries.length > 0 && (
                  <p className="mt-1 text-xs text-asrt-muted">The grid is full.</p>
                )}
                {entries.length > 0 && (
                  <ul className="mt-2 divide-y divide-white/10">
                    {entries.map((entry) => {
                      const details = [
                        entry.car_number && `#${entry.car_number}`,
                        entry.car_model,
                        entry.team_name,
                      ].filter(Boolean).join(" · ");
                      return (
                        <li key={entry.id} className="break-words py-2 text-sm">
                          <p className="text-white">{entry.racing_name}</p>
                          {details && <p className="text-asrt-muted">{details}</p>}
                          <time dateTime={entry.created_at} className="text-xs text-asrt-muted">
                            {new Date(entry.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                          </time>
                          {status === "completed" && ["registered","confirmed"].includes(entryStatus) && (
                            <details className="mt-2">
                              <summary className="cursor-pointer text-asrt-goldLight">Publish result</summary>
                              <form className="mt-2 grid gap-2" onSubmit={async e => {
                                e.preventDefault();
                                const data = new FormData(e.currentTarget);
                                if (!window.confirm("Publish this verified result for " + entry.racing_name + "?")) return;
                                setActionInProgress(true);
                                try {
                                  await adminRequest("/admin/racing/events/" + event.id + "/results", {
                                    method:"POST", body:JSON.stringify({entry_id:entry.id, position:Number(data.get("position")),
                                      laps_completed:Number(data.get("laps")), points_awarded:Number(data.get("points")), status_flag:data.get("flag")}),
                                  });
                                  onNotify("ok", "Verified result published for " + entry.racing_name + ".");
                                  refreshRoster();
                                } catch (err) { onNotify("err", err instanceof Error ? err.message : "Could not publish result."); }
                                finally { setActionInProgress(false); }
                              }}>
                                <label>Position<input className={INPUT_CLASS} type="number" name="position" min="1" max="500" required /></label>
                                <label>Laps completed<input className={INPUT_CLASS} type="number" name="laps" min="0" required /></label>
                                <label>Points<input className={INPUT_CLASS} type="number" name="points" min="0" required /></label>
                                <label>Classification<select name="flag" className={INPUT_CLASS}>
                                  {["finished","dnf","dns","dsq"].map(flag => <option value={flag} key={flag}>{flag.toUpperCase()}</option>)}
                                </select></label>
                                <button type="submit" disabled={actionInProgress} className={SECONDARY_BUTTON_CLASS}>Publish verified result</button>
                              </form>
                            </details>
                          )}
                          {upcoming && (entryStatus === "registered" || entryStatus === "waitlist") && (
                            <button
                              type="button"
                              disabled={actionInProgress || (entryStatus === "waitlist" && full)}
                              aria-label={`Confirm entry for ${entry.racing_name}`}
                              onClick={() => void confirmEntry(entry)}
                              className={`mt-2 block ${SECONDARY_BUTTON_CLASS}`}
                            >
                              {entryStatus === "waitlist" ? "Confirm from waitlist" : "Confirm entry"}
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            ))}
          </div>
        )
      )}
    </section>
  );
}

export function RacingEventsManager({ owner, onNotify }: { owner: boolean; onNotify: Notify }) {
  const [events, setEvents] = useState<AdminRacingEvent[]>([]);
  const [form, setForm] = useState(EMPTY_EVENT);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [rosterEventId, setRosterEventId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);
  const titleInput = useRef<HTMLInputElement>(null);
  const scheduled = form.status === "scheduled";
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      setEvents(await adminApi.listRacingEvents());
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "Could not load racing events.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  function setField<K extends keyof EventForm>(key: K, value: EventForm[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function editEvent(event: AdminRacingEvent) {
    setEditingId(event.id);
    setForm({
      title: event.title,
      simulator: event.simulator,
      track_name: event.track_name,
      championship_name: event.championship_name ?? "",
      car_class: event.car_class,
      max_entries: event.max_entries?.toString() ?? "",
      briefing_markdown: event.briefing_markdown,
      status: event.status,
      eligibility: event.eligibility ?? "driver",
      registration_opens_at: toLocalInput(event.registration_opens_at),
      registration_closes_at: toLocalInput(event.registration_closes_at),
      starts_at: toLocalInput(event.starts_at),
      ends_at: toLocalInput(event.ends_at),
      is_featured: event.is_featured,
    });
    titleInput.current?.focus();
  }

  function resetForm() {
    setEditingId(null);
    setForm(EMPTY_EVENT);
  }

  function draftInput(): AdminRacingEventInput {
    return {
      ...form, title: form.title.trim(), track_name: form.track_name.trim(),
      championship_name: form.championship_name.trim() || null, car_class: form.car_class.trim(),
      max_entries: form.max_entries ? Number(form.max_entries) : null,
      registration_opens_at: toUtc(form.registration_opens_at),
      registration_closes_at: toUtc(form.registration_closes_at),
      starts_at: toUtc(form.starts_at), ends_at: toUtc(form.ends_at),
    };
  }

  async function saveEvent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    try {
      const input = draftInput();
      if (scheduled) {
        const opens = Date.parse(input.registration_opens_at ?? "");
        const closes = Date.parse(input.registration_closes_at ?? "");
        const starts = Date.parse(input.starts_at ?? "");
        const ends = Date.parse(input.ends_at ?? "");
        if (!(opens < closes && closes <= starts && starts < ends)) {
          onNotify("err", "Registration must open before it closes. Close it by the race start, and set the end after the start.");
          return;
        }
      }
      if (input.status !== "draft" && !window.confirm("Apply " + STATUS_LABELS[input.status] + " to " + input.title + "?")) return;
      if (editingId) {
        await adminApi.updateRacingEvent(editingId, input);
      } else {
        await adminApi.createRacingEvent(input);
      }
      onNotify("ok", editingId ? "Event updated." : "Event created.");
      resetForm();
      await loadEvents();
    } catch (error) {
      onNotify("err", error instanceof Error ? error.message : "Could not save the racing event.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="space-y-4" aria-label="Racing events">
      <h2 className="font-display text-2xl font-bold uppercase text-white">
        Racing Events &amp; Championships
      </h2>
      <form onSubmit={saveEvent} className="space-y-4 border border-white/10 bg-black/40 p-4">
        <h3 className="font-display text-xl font-bold text-white">
          {editingId ? "Edit event" : "Create event"}
        </h3>
        <fieldset disabled={saving} className="grid min-w-0 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <label className={LABEL_CLASS}>
            Event title
            <input
              ref={titleInput}
              type="text"
              required
              minLength={3}
              maxLength={200}
              value={form.title}
              onChange={(event) => setField("title", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Simulator
            <select
              value={form.simulator}
              onChange={(event) => setField("simulator", event.target.value as EventForm["simulator"])}
              className={INPUT_CLASS}
            >
              {Object.entries(SIMULATOR_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className={LABEL_CLASS}>
            Track
            <input
              type="text"
              maxLength={160}
              value={form.track_name}
              onChange={(event) => setField("track_name", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Championship
            <input
              type="text"
              maxLength={160}
              value={form.championship_name}
              onChange={(event) => setField("championship_name", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Car class
            <input
              type="text"
              maxLength={120}
              value={form.car_class}
              onChange={(event) => setField("car_class", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Entry limit
            <input
              type="number"
              min={1}
              max={500}
              placeholder="Unlimited"
              value={form.max_entries}
              onChange={(event) => setField("max_entries", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Registration eligibility
            <select
              value={form.eligibility}
              onChange={(event) => setField("eligibility", event.target.value as RacingEventEligibility)}
              className={INPUT_CLASS}
            >
              {Object.entries(RACING_EVENT_ELIGIBILITY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className={`${LABEL_CLASS} sm:col-span-2 lg:col-span-3`}>
            Race briefing
            <textarea
              rows={3}
              maxLength={20000}
              value={form.briefing_markdown}
              onChange={(event) => setField("briefing_markdown", event.target.value)}
              className={INPUT_CLASS}
            />
          </label>
          <label className={LABEL_CLASS}>
            Status and scheduling
            <select
              value={form.status}
              onChange={(event) => setField("status", event.target.value as AdminRacingEventStatus)}
              className={INPUT_CLASS}
            >
              <optgroup label="Manual status">
                {MANUAL_STATUSES.map((status) => (
                  <option key={status} value={status}>{STATUS_LABELS[status]}</option>
                ))}
              </optgroup>
              <option value="scheduled">{STATUS_LABELS.scheduled}</option>
            </select>
          </label>
          <label className="flex items-center gap-2 self-end py-2 text-sm text-white">
            <input
              type="checkbox"
              checked={form.is_featured}
              onChange={(event) => setField("is_featured", event.target.checked)}
            />
            Featured event
          </label>
          <div className="grid gap-3 border-t border-white/10 pt-4 sm:col-span-2 sm:grid-cols-2 lg:col-span-3">
            <p className="text-xs text-asrt-muted sm:col-span-2">
              Times use your device’s time zone ({timeZone}).
              {scheduled && " The schedule controls registration and the race status on ASRT."}
              {editingId && " Entered drivers receive schedule changes and cancellations in the Driver Portal."}
            </p>
            {SCHEDULE_FIELDS.filter((field) => scheduled || !field.scheduledOnly).map(({ key, label }) => (
              <label key={key} className={LABEL_CLASS}>
                {label}
                <input
                  type="datetime-local"
                  step={1}
                  value={form[key]}
                  required={scheduled}
                  onChange={(event) => setField(key, event.target.value)}
                  className={INPUT_CLASS}
                />
              </label>
            ))}
          </div>
          <div className="min-w-0 space-y-3 sm:col-span-2 lg:col-span-3">
            <DraftPreview>
              <RaceView evt={{ ...draftInput(), id:editingId || "draft", slug:"preview", entries:[], results:[] }} />
            </DraftPreview>
            {owner && <RevisionTools resource={"racing-" + (editingId || "new")} content={draftInput()} onNotify={onNotify}
              restore={draft => {
                editEvent({ ...draft, id:editingId || "", slug:"", effective_status:draft.status, entries_count:0, results_count:0 });
                setEditingId(editingId);
              }} />}
          </div>
          <div className="flex gap-2 sm:col-span-2 lg:col-span-3">
            <button
              type="submit"
              className="bg-asrt-accent px-4 py-2 font-mono text-xs font-semibold uppercase text-white disabled:opacity-50"
            >
              {saving ? "Saving…" : editingId ? "Save changes" : "Create event"}
            </button>
            {editingId && (
              <button type="button" onClick={resetForm} className={SECONDARY_BUTTON_CLASS}>
                Cancel edit
              </button>
            )}
          </div>
        </fieldset>
      </form>

      <div className="flex items-center justify-between gap-3">
        <h3 className="font-display text-xl font-bold text-white">All events ({events.length})</h3>
        <button type="button" disabled={loading} onClick={loadEvents} className={SECONDARY_BUTTON_CLASS}>
          {loading ? "Loading…" : "Refresh events"}
        </button>
      </div>
      {loadError && <p role="alert" className="text-sm text-red-300">{loadError}</p>}
      {!loading && !loadError && events.length === 0 && (
        <p className="border border-dashed border-white/10 p-4 text-sm text-asrt-muted">
          No events yet. Create your first race above.
        </p>
      )}
      <ul className="space-y-2">
        {events.map((event) => {
          const status = event.effective_status || event.status;
          const rosterOpen = rosterEventId === event.id;
          const rosterId = `racing-event-entries-${event.id}`;
          return (
            <li key={event.id} className="space-y-2 border border-white/10 bg-black/40 p-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h4 className="font-semibold text-white">{event.title}</h4>
                  <p className="text-sm text-asrt-muted">
                    {SIMULATOR_LABELS[event.simulator] ?? event.simulator}
                    {event.track_name && ` · ${event.track_name}`}
                    {` · ${STATUS_LABELS[status] ?? status}`}
                    {event.status === "scheduled" && " · Automatic schedule"}
                  </p>
                  <p className="text-xs text-asrt-muted">
                    {event.entries_count} active entries · {event.results_count} results
                  </p>
                  <p className="text-xs text-asrt-muted">
                    Registration · {RACING_EVENT_ELIGIBILITY_LABELS[event.eligibility ?? "driver"]}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    aria-label={`${rosterOpen ? "Hide" : "View"} entries for ${event.title}`}
                    aria-expanded={rosterOpen}
                    aria-controls={rosterId}
                    onClick={() => setRosterEventId(rosterOpen ? null : event.id)}
                    className={SECONDARY_BUTTON_CLASS}
                  >
                    {rosterOpen ? "Hide entries" : "View entries"}
                  </button>
                  <button
                    type="button"
                    aria-label={`Edit ${event.title}`}
                    disabled={saving}
                    onClick={() => editEvent(event)}
                    className={SECONDARY_BUTTON_CLASS}
                  >
                    Edit event
                  </button>
                </div>
              </div>
              <dl className="flex flex-wrap gap-x-5 gap-y-2 text-xs">
                {SCHEDULE_FIELDS.map(({ key, label }) => {
                  const time = event[key];
                  if (!time) return null;
                  return (
                    <div key={key}>
                      <dt className="text-asrt-muted">{label}</dt>
                      <dd className="text-white">
                        <time dateTime={time}>
                          {new Date(time).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                        </time>
                      </dd>
                    </div>
                  );
                })}
              </dl>
              <div id={rosterId} hidden={!rosterOpen}>
                {rosterOpen && <EventRoster event={event} onNotify={onNotify} />}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
