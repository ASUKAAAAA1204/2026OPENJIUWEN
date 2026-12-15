const logoutBus = typeof BroadcastChannel === "function" ? new BroadcastChannel("ict32-exit") : null;
const logoutKey = "ict32-exit";
let leaving = false;
function closeReader() {
  leaving = true;
  pause("session");
  $("logout").disabled = true;
  $("dismiss").disabled = true;
  text("exit-status", "已停止查阅，摘录已清除。");
}
if (logoutBus) logoutBus.onmessage = closeReader;
window.addEventListener("storage", e => {
  if (e.key === logoutKey && e.newValue) closeReader();
});
$("logout").addEventListener("click", async () => {
  if (leaving) return;
  closeReader();
  logoutBus?.postMessage("exit");
  try {
    localStorage.setItem(logoutKey, crypto.randomUUID());
    localStorage.removeItem(logoutKey);
  } catch {}
  text("exit-status", "摘录已清除，正在结束会话。");
  try {
    const r = await fetch("/api/logout", {method:"POST", credentials:"same-origin",
      cache:"no-store", redirect:"error", headers:{"Content-Type":"application/json"},
      body:"{}", signal:AbortSignal.timeout(10000)});
    if (r.status !== 204) throw new Error("unconfirmed");
    text("exit-status", "已退出查阅。再次查阅请获取新入口。");
  } catch {
    text("exit-status", "本页已停止查阅，服务端退出尚未确认。请重试或联系本机负责人。");
    leaving = false;
    $("logout").disabled = false;
  }
});
