import { PUBLIC_API_BASE } from "@/lib/api";

export async function notificationRequest<T>(path: string, method = "GET", payload?: unknown): Promise<T> {
  const response = await fetch(PUBLIC_API_BASE + path, {
    method,
    credentials: "include",
    cache: "no-store",
    ...(payload !== undefined ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new Error(typeof data?.detail === "string"
      ? data.detail
      : data?.detail?.[0]?.msg || "The notification service is unavailable. Please try again.");
  }
  return data as T;
}
