"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Ban,
  Check,
  MessageSquare,
  Send,
  ShieldAlert,
  Trash2,
  UserCheck,
  UserX,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";

import {
  getSocialWebSocketUrl,
  isSocialAccessDenied,
  socialApi,
  type ConversationItem,
  type DirectMessageItem,
  type FriendsOverviewPayload,
} from "@/lib/driver-api";

export function DriverSocialPanel({
  mode,
  initialConversationId,
  onNotify,
  onAccessLost,
  onOpenChatTab,
}: {
  mode: "friends" | "chat";
  initialConversationId?: string | null;
  onNotify: (type: "success" | "error", text: string) => void;
  onAccessLost: () => void;
  onOpenChatTab: (conversationId: string) => void;
}) {
  const [friends, setFriends] = useState<FriendsOverviewPayload | null>(null);
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [selectedConvId, setSelectedConvId] = useState<string | null>(
    initialConversationId || null
  );
  const [messages, setMessages] = useState<DirectMessageItem[]>([]);
  const [hasOlder, setHasOlder] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [reportingMsgId, setReportingMsgId] = useState<string | null>(null);
  const [reportReason, setReportReason] = useState("");
  const accessLost = useRef(false);
  const latestMessageRequest = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const selected = useRef<string | null>(null);
  const oldestLoaded = useRef<string | null>(null);

  const lockPanel = useCallback(() => {
    if (!accessLost.current) {
      accessLost.current = true;
      onAccessLost();
    }
  }, [onAccessLost]);

  const trySocialRequest = useCallback(
    async <T,>(request: () => Promise<T>, fallbackMessage?: string): Promise<T | undefined> => {
      if (accessLost.current) return;
      try {
        const data = await request();
        return accessLost.current ? undefined : data;
      } catch (error) {
        if (isSocialAccessDenied(error)) {
          lockPanel();
        } else if (fallbackMessage && !accessLost.current) {
          onNotify("error", error instanceof Error ? error.message : fallbackMessage);
        }
      }
    },
    [lockPanel, onNotify],
  );

  const loadFriends = useCallback(async () => {
    const data = await trySocialRequest(socialApi.listFriends);
    if (data) setFriends(data);
  }, [trySocialRequest]);

  const loadConversations = useCallback(async () => {
    const data = await trySocialRequest(socialApi.listConversations);
    if (!data) return;
    setConversations(data.conversations);
    setSelectedConvId((prev) => prev || initialConversationId || data.conversations[0]?.conversation_id || null);
  }, [initialConversationId, trySocialRequest]);

  const loadMessages = useCallback(async (convId: string) => {
    const requestId = ++latestMessageRequest.current;
    const pinnedToBottom = !scroller.current ||
      scroller.current.scrollHeight - scroller.current.scrollTop - scroller.current.clientHeight < 64;
    const data = await trySocialRequest(() => socialApi.listMessages(convId, document.visibilityState === "visible"));
    if (data && requestId === latestMessageRequest.current) {
      if (!oldestLoaded.current) setHasOlder(data.has_older);
      setMessages((prev) => {
        if (!oldestLoaded.current) return data.messages;
        const ids = new Set(data.messages.map((message) => message.id));
        return [...prev.filter((message) => message.conversation_id === convId && !ids.has(message.id)), ...data.messages];
      });
      if (pinnedToBottom) requestAnimationFrame(() => {
        if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
      });
    }
  }, [trySocialRequest]);

  async function loadOlder(convId: string, firstId: string) {
    if (loadingOlder) return;
    setLoadingOlder(true);
    try {
      const data = await trySocialRequest(() => socialApi.listMessages(convId, false, firstId), "Could not load earlier messages.");
      if (!data || selected.current !== convId) return;
      const oldHeight = scroller.current?.scrollHeight || 0;
      oldestLoaded.current = data.messages[0]?.id || firstId;
      setMessages((prev) => [...data.messages, ...prev]);
      setHasOlder(data.has_older);
      requestAnimationFrame(() => {
        if (scroller.current) scroller.current.scrollTop += scroller.current.scrollHeight - oldHeight;
      });
    } finally {
      setLoadingOlder(false);
    }
  }

  useEffect(() => {
    selected.current = selectedConvId;
    latestMessageRequest.current++;
    oldestLoaded.current = null;
    setHasOlder(false);
    setMessages([]);
    setDraft("");
    setReportingMsgId(null);
    setReportReason("");
  }, [selectedConvId]);

  useEffect(() => {
    if (initialConversationId) {
      setSelectedConvId(initialConversationId);
    }
  }, [initialConversationId]);

  useEffect(() => {
    void (mode === "friends" ? loadFriends() : loadConversations());
  }, [mode, loadFriends, loadConversations]);

  useEffect(() => {
    const refreshAccess = () => {
      if (document.visibilityState !== "visible") return;
      if (mode === "chat" && selectedConvId) {
        void loadMessages(selectedConvId).then(loadConversations);
      } else {
        void (mode === "friends" ? loadFriends() : loadConversations());
      }
    };
    const interval = window.setInterval(refreshAccess, wsConnected ? 30_000 : 15_000);
    document.addEventListener("visibilitychange", refreshAccess);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refreshAccess);
    };
  }, [loadConversations, loadFriends, loadMessages, mode, selectedConvId, wsConnected]);

  useEffect(() => {
    if (mode === "chat" && selectedConvId) {
      loadMessages(selectedConvId).then(() => loadConversations());
    }
  }, [mode, selectedConvId, loadMessages, loadConversations]);

  // Lightweight live WebSocket with clean REST fallback
  useEffect(() => {
    if (mode !== "chat") return;
    let alive = true;
    let ws: WebSocket | undefined;
    try {
      ws = new WebSocket(getSocialWebSocketUrl());
      ws.onopen = () => {
        if (alive) setWsConnected(true);
      };
      ws.onclose = (event) => {
        if (!alive) return;
        setWsConnected(false);
        if (event.code === 4401 || event.code === 4403) lockPanel();
        else void loadConversations();
      };
      ws.onerror = () => {
        if (alive) setWsConnected(false);
      };
      ws.onmessage = (event) => {
        try {
          const parsed = JSON.parse(event.data);
          if (parsed.type === "direct_message") {
            loadConversations();
            if (parsed.conversation_id === selectedConvId) {
              loadMessages(parsed.conversation_id);
            }
          }
        } catch {
          // ignore non-json pong
        }
      };
    } catch {
      setWsConnected(false);
    }
    return () => {
      alive = false;
      ws?.close();
    };
  }, [mode, selectedConvId, loadConversations, loadMessages, lockPanel]);

  async function handleSendMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedConvId || !draft.trim()) return;
    setSending(true);
    try {
      const created = await trySocialRequest(
        () => socialApi.sendMessage(selectedConvId, draft.trim()),
        "Could not send message.",
      );
      if (!created || selected.current !== selectedConvId) return;
      setMessages((prev) => prev.some((message) => message.id === created.id) ? prev : [...prev, created]);
      setDraft("");
      requestAnimationFrame(() => {
        if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
      });
      await loadConversations();
    } finally {
      setSending(false);
    }
  }

  async function handleDeleteMessage(msgId: string) {
    const result = await trySocialRequest(() => socialApi.deleteMessage(msgId), "Could not delete message.");
    if (!result) return;
    setMessages((prev) =>
      prev.map((m) => (m.id === msgId ? { ...m, is_deleted: true, body: "" } : m))
    );
    await loadConversations();
    if (!accessLost.current) onNotify("success", "Message deleted.");
  }

  async function handleReportMessage(msg: DirectMessageItem) {
    if (!reportReason.trim() || reportReason.trim().length < 5) {
      onNotify("error", "Please enter at least 5 characters explaining the issue.");
      return;
    }
    const report = await trySocialRequest(
      () => socialApi.submitReport({
        reported_driver_id: msg.sender_driver_id,
        message_id: msg.id,
        category: "message_abuse",
        details: reportReason.trim(),
      }),
      "Could not report message.",
    );
    if (!report) return;
    setReportingMsgId(null);
    setReportReason("");
    onNotify("success", "Message reported for audited ASRT moderation review.");
  }

  async function updateFriends(request: () => Promise<unknown>, successMessage: string) {
    const result = await trySocialRequest(request, "Could not update your friends list.");
    if (!result) return;
    await loadFriends();
    if (!accessLost.current) onNotify("success", successMessage);
  }

  if (mode === "friends") {
    return (
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="font-display text-3xl font-bold uppercase text-white">
              ASRT Friends &amp; Requests
            </h2>
            <p className="mt-1 text-xs text-asrt-muted">
              Find racers in the{" "}
              <Link href="/drivers" className="text-asrt-accent hover:underline">
                Drivers Directory
              </Link>{" "}
              to add them.
            </p>
          </div>
          <Link href="/drivers/portal?tab=notifications" className="text-sm text-asrt-gold hover:underline">
            Notification settings
          </Link>
        </div>

        {/* Incoming Requests */}
        <div className="border border-white/10 bg-black/40 p-5">
          <h3 className="font-mono text-xs uppercase tracking-wider text-asrt-accent">
            Incoming Requests ({friends?.counts.incoming ?? 0})
          </h3>
          {friends && friends.incoming.length > 0 ? (
            <div className="mt-3 space-y-2.5">
              {friends.incoming.map((req) => (
                <div
                  key={req.friendship_id}
                  className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-asrt-surface p-3.5"
                >
                  <div>
                    <Link
                      href={`/drivers/${req.driver.slug}`}
                      className="font-display text-xl font-bold uppercase text-white hover:text-asrt-accent"
                    >
                      {req.driver.racing_name}
                    </Link>
                    <p className="font-mono text-[10px] uppercase text-asrt-muted">
                      Sent {new Date(req.created_at).toLocaleDateString()}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => updateFriends(
                        () => socialApi.acceptFriendRequest(req.friendship_id),
                        `Accepted ${req.driver.racing_name}'s friend request.`,
                      )}
                      className="inline-flex items-center gap-1 bg-emerald-600 px-3 py-1.5 font-mono text-xs uppercase text-white hover:bg-emerald-500"
                    >
                      <Check className="h-3.5 w-3.5" />
                      <span>Accept</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => updateFriends(
                        () => socialApi.declineFriendRequest(req.friendship_id),
                        "Request declined.",
                      )}
                      className="inline-flex items-center gap-1 border border-white/15 px-3 py-1.5 font-mono text-xs uppercase text-asrt-muted hover:text-white"
                    >
                      <X className="h-3.5 w-3.5" />
                      <span>Decline</span>
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-2 text-xs text-asrt-muted">No incoming friend requests right now.</p>
          )}
        </div>

        {/* Accepted Friends */}
        <div className="border border-white/10 bg-black/40 p-5">
          <h3 className="font-mono text-xs uppercase tracking-wider text-emerald-400">
            Accepted ASRT Friends ({friends?.counts.friends ?? 0})
          </h3>
          {friends && friends.accepted.length > 0 ? (
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              {friends.accepted.map((item) => (
                <div
                  key={item.friendship_id}
                  className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-asrt-surface p-4"
                >
                  <div>
                    <Link
                      href={`/drivers/${item.driver.slug}`}
                      className="font-display text-xl font-bold uppercase text-white hover:text-asrt-accent"
                    >
                      {item.driver.racing_name}
                    </Link>
                    <p className="font-mono text-[10px] uppercase text-asrt-muted">
                      {item.driver.discord_username
                        ? `Discord: ${item.driver.discord_username}`
                        : "ASRT Friend"}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={async () => {
                        const conv = await trySocialRequest(
                          () => socialApi.openConversationWith(item.driver.driver_id),
                          "Could not open conversation.",
                        );
                        if (conv) onOpenChatTab(conv.conversation_id);
                      }}
                      className="inline-flex items-center gap-1 bg-asrt-accent px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:bg-asrt-accentHover"
                    >
                      <MessageSquare className="h-3.5 w-3.5" />
                      <span>Chat</span>
                    </button>
                    <button
                      type="button"
                      title="Remove friend"
                      onClick={() => updateFriends(
                        () => socialApi.removeFriend(item.driver.driver_id),
                        `Removed ${item.driver.racing_name}.`,
                      )}
                      className="border border-white/10 p-1.5 text-asrt-muted hover:text-red-400"
                    >
                      <UserX className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-2 text-xs text-asrt-muted">
              No friends yet. Visit any driver profile in the ASRT Drivers Directory to send a
              friend request.
            </p>
          )}
        </div>

        {/* Outgoing & Blocked */}
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="border border-white/10 bg-black/40 p-5">
            <h3 className="font-mono text-xs uppercase tracking-wider text-white">
              Outgoing Requests ({friends?.counts.outgoing ?? 0})
            </h3>
            {friends && friends.outgoing.length > 0 ? (
              <div className="mt-3 space-y-2">
                {friends.outgoing.map((req) => (
                  <div
                    key={req.friendship_id}
                    className="flex items-center justify-between border border-white/10 px-3 py-2 text-xs"
                  >
                    <span className="font-semibold text-white">{req.driver.racing_name}</span>
                    <button
                      type="button"
                      onClick={() => updateFriends(
                        () => socialApi.cancelFriendRequest(req.friendship_id),
                        "Outgoing request cancelled.",
                      )}
                      className="font-mono text-[10px] uppercase text-amber-300 hover:underline"
                    >
                      Cancel
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-xs text-asrt-muted">None pending.</p>
            )}
          </div>

          <div className="border border-white/10 bg-black/40 p-5">
            <h3 className="font-mono text-xs uppercase tracking-wider text-red-400">
              Blocked Drivers ({friends?.counts.blocked ?? 0})
            </h3>
            {friends && friends.blocked.length > 0 ? (
              <div className="mt-3 space-y-2">
                {friends.blocked.map((blk) => (
                  <div
                    key={blk.block_id}
                    className="flex items-center justify-between border border-white/10 px-3 py-2 text-xs"
                  >
                    <span className="flex items-center gap-1.5 text-white">
                      <Ban className="h-3.5 w-3.5 text-red-400" />
                      {blk.driver.racing_name}
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        await updateFriends(
                          () => socialApi.unblockDriver(blk.driver.driver_id),
                          `Unblocked ${blk.driver.racing_name}.`,
                        );
                      }}
                      className="font-mono text-[10px] uppercase text-emerald-300 hover:underline"
                    >
                      Unblock
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-xs text-asrt-muted">No blocked drivers.</p>
            )}
          </div>
        </div>
      </div>
    );
  }

  // PRIVATE CHAT MODE
  const activeConv = conversations.find((c) => c.conversation_id === selectedConvId) || null;
  const activeMessages = messages.filter((message) => message.conversation_id === selectedConvId);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-display text-3xl font-bold uppercase text-white">
            Private Driver Messages
          </h2>
          <p className="text-xs text-asrt-muted">
            One-to-one chat between accepted ASRT friends only. Strict participant isolation.
          </p>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 border px-2.5 py-1 font-mono text-[10px] uppercase ${
            wsConnected
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
              : "border-white/15 bg-black/40 text-asrt-muted"
          }`}
        >
          {wsConnected ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />}
          <span>{wsConnected ? "Live WebSocket Connected" : "REST Sync Active"}</span>
        </span>
      </div>

      <div className="grid min-h-[460px] gap-4 lg:grid-cols-12">
        {/* Conversations List */}
        <div className="space-y-2 border border-white/10 bg-black/40 p-3 lg:col-span-4">
          <p className="px-1 font-mono text-[10px] uppercase tracking-wider text-asrt-muted">
            Conversations ({conversations.length})
          </p>
          {conversations.length > 0 ? (
            conversations.map((conv) => (
              <button
                key={conv.conversation_id}
                type="button"
                onClick={() => setSelectedConvId(conv.conversation_id)}
                className={`w-full border p-3 text-left transition-colors ${
                  selectedConvId === conv.conversation_id
                    ? "border-asrt-accent bg-asrt-accent/15 text-white"
                    : "border-white/10 bg-asrt-surface text-asrt-muted hover:text-white"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-display text-lg font-bold uppercase text-white">
                    {conv.other_driver.racing_name}
                  </span>
                  {conv.unread_count > 0 && (
                    <span className="bg-asrt-accent px-1.5 py-0.5 font-mono text-[10px] font-bold text-white">
                      {conv.unread_count}
                    </span>
                  )}
                </div>
                <p className="mt-1 truncate text-xs text-asrt-muted">
                  {conv.last_message_preview || "No messages yet"}
                </p>
              </button>
            ))
          ) : (
            <div className="p-4 text-xs text-asrt-muted">
              No private conversations yet. Accept a friend request and click{" "}
              <strong>Chat</strong> in your Friends tab.
            </div>
          )}
        </div>

        {/* Message Thread */}
        <div className="flex flex-col justify-between border border-white/10 bg-black/40 p-4 lg:col-span-8">
          {activeConv ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
                <div>
                  <Link
                    href={`/drivers/${activeConv.other_driver.slug}`}
                    className="font-display text-2xl font-bold uppercase text-white hover:text-asrt-accent"
                  >
                    {activeConv.other_driver.racing_name}
                  </Link>
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    {activeConv.can_send ? "Accepted ASRT Friend" : "Messaging Unavailable"}
                  </p>
                </div>
                {activeConv.can_send && (
                  <button type="button" className="min-h-10 px-2 text-xs text-red-300"
                    onClick={async () => {
                      if (!window.confirm("Block this driver and end the friendship?")) return;
                      const result = await trySocialRequest(
                        () => socialApi.blockDriver(activeConv.other_driver.driver_id), "Could not block this driver."
                      );
                      if (result) {
                        await loadConversations();
                        onNotify("success", "Driver blocked. Manage blocks in Friends.");
                      }
                    }}>
                    Block
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => loadMessages(activeConv.conversation_id)}
                  className="border border-white/15 px-2.5 py-1 font-mono text-[10px] uppercase text-asrt-muted hover:text-white"
                >
                  Refresh
                </button>
              </div>

              <div ref={scroller} aria-label="Messages" className="my-4 flex-1 space-y-3 overflow-y-auto max-h-[340px] pr-1">
                {hasOlder && activeMessages.length > 0 && (
                  <button type="button" disabled={loadingOlder}
                    className="min-h-10 w-full border border-white/15 text-sm text-asrt-gold hover:border-asrt-gold"
                    onClick={() => loadOlder(activeConv.conversation_id, activeMessages[0].id)}>
                    {loadingOlder ? "Loading…" : "Load earlier messages"}
                  </button>
                )}
                {activeMessages.length > 0 ? (
                  activeMessages.map((m) => (
                    <div
                      key={m.id}
                      className={`flex flex-col ${m.is_mine ? "items-end" : "items-start"}`}
                    >
                      <div
                        className={`max-w-[82%] border px-3.5 py-2.5 text-sm ${
                          m.is_deleted
                            ? "border-white/10 bg-black/50 italic text-asrt-muted"
                            : m.is_mine
                            ? "border-asrt-accent/40 bg-asrt-accent/20 text-white"
                            : "border-white/15 bg-asrt-surface text-asrt-text"
                        }`}
                      >
                        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                          {m.is_deleted ? "[Message deleted by sender]" : m.body.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&")}
                        </p>
                        <div className="mt-1.5 flex items-center justify-between gap-4 font-mono text-[10px] text-asrt-muted">
                          <time dateTime={m.created_at}>
                            {new Date(m.created_at).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" })}
                            {m.is_mine && !m.is_deleted && (m.read ? " · Read" : " · Sent")}
                          </time>
                          <div className="flex items-center gap-2">
                            {m.is_mine && !m.is_deleted && (
                              <button
                                type="button"
                                onClick={() => handleDeleteMessage(m.id)}
                                aria-label="Delete message" title="Delete message"
                                className="hover:text-red-400"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            )}
                            {!m.is_mine && !m.is_deleted && (
                              <button
                                type="button"
                                onClick={() => setReportingMsgId(m.id)}
                                aria-label="Report message" title="Report message"
                                className="hover:text-amber-300"
                              >
                                <ShieldAlert className="h-3 w-3" />
                              </button>
                            )}
                          </div>
                        </div>
                      </div>

                      {reportingMsgId === m.id && (
                        <div className="mt-2 flex w-full max-w-md items-center gap-2 border border-amber-500/40 bg-amber-500/10 p-2">
                          <input
                            type="text"
                            value={reportReason}
                            onChange={(e) => setReportReason(e.target.value)}
                            aria-label="Reason for reporting this message" placeholder="Reason for reporting this message..."
                            className="min-w-0 flex-1 bg-black/60 px-2 py-1 text-xs text-white"
                          />
                          <button
                            type="button"
                            onClick={() => handleReportMessage(m)}
                            className="bg-amber-500 px-2.5 py-1 font-mono text-[10px] font-bold uppercase text-black"
                          >
                            Send
                          </button>
                          <button
                            type="button"
                            onClick={() => setReportingMsgId(null)}
                            className="px-1.5 text-xs text-asrt-muted"
                          >
                            Cancel
                          </button>
                        </div>
                      )}
                    </div>
                  ))
                ) : (
                  <p className="py-10 text-center text-xs text-asrt-muted">
                    No messages yet. Say hello to start racing together!
                  </p>
                )}
              </div>

              {activeConv.can_send ? (
                <form onSubmit={handleSendMessage} className="flex gap-2 border-t border-white/10 pt-3">
                  <input
                    type="text"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    aria-label="Message" placeholder={`Message ${activeConv.other_driver.racing_name}...`}
                    maxLength={2000}
                    className="min-w-0 flex-1 border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                  />
                  <button
                    type="submit"
                    disabled={sending || !draft.trim()}
                    className="asrt-panel-chamfer inline-flex items-center gap-1.5 bg-asrt-accent px-5 py-2.5 font-mono text-xs font-semibold uppercase text-white hover:bg-asrt-accentHover disabled:opacity-40"
                  >
                    <Send className="h-3.5 w-3.5" />
                    <span>Send</span>
                  </button>
                </form>
              ) : (
                <div className="border-t border-white/10 pt-3 text-xs text-amber-300">
                  Messaging is disabled because you are no longer friends or a block is active.
                </div>
              )}
            </>
          ) : (
            <div className="flex h-full flex-col items-center justify-center text-center text-xs text-asrt-muted">
              <UserCheck className="h-8 w-8 text-asrt-accent/60" />
              <p className="mt-3">Select a conversation on the left to view messages.</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
