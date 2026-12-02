const identityKeys = new Set([
  "id", "chat", "chatId", "chat_id", "cid", "conversation", "conversationId",
  "conversation_id", "session", "session_id", "thread", "thread_id",
]);

export function targetOf(raw) {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if (url.protocol !== "https:" || url.username || url.password) return null;
    const path = url.pathname.replace(/\/+$/, "").replace(/%[a-f\d]{2}/gi, value => value.toUpperCase()) || "/";
    const entries = [...url.searchParams]
      .filter(([name, value]) => identityKeys.has(name) && /^[A-Za-z0-9_.~-]{1,128}$/.test(value))
      .sort(([a, b], [c, d]) => a === c ? (b < d ? -1 : b > d ? 1 : 0) : a < c ? -1 : 1);
    const query = entries.map(([name, value]) => name + "=" + value).join("&");
    return url.origin + path + (query ? "?" + query : "");
  } catch {
    return null;
  }
}
