// readalong: speak opencode's final reply when a turn finishes (opencode 2.x plugin).
import { spawn } from "node:child_process";
import { appendFileSync } from "node:fs";

const BIN = "__READALONG_BIN__";
const LOG = process.env.HOME + "/.cache/readalong/hook-errors.log";

// argv, not stdin: the detached hook outlives `opencode run`
const say = (text, sessionID) => {
  const payload = JSON.stringify({ text, cwd: process.cwd(), sessionID });
  const p = spawn(BIN, ["hook", "opencode", payload], { stdio: "ignore", detached: true });
  p.unref();
};

export default {
  id: "readalong",
  setup: async (api) => {
    let stopped = false;
    const last = new Map(); // sessionID -> latest assistant message { msg, texts }
    (async () => {
      try {
        for await (const ev of api.event.subscribe()) {
          if (stopped) break;
          const d = ev?.data ?? ev?.properties ?? {};
          const sid = d.sessionID ?? d.sessionId;
          if (ev?.type === "session.text.ended" && d.text) {
            const cur = last.get(sid);
            if (!cur || cur.msg !== d.assistantMessageID) last.set(sid, { msg: d.assistantMessageID, texts: [d.text] });
            else cur.texts.push(d.text);
          } else if (ev?.type === "session.execution.succeeded") {
            const text = last.get(sid)?.texts.join("\n\n") ?? "";
            last.delete(sid);
            if (text.trim()) say(text, sid);
          }
        }
      } catch (e) {
        try { appendFileSync(LOG, `${new Date().toISOString()} opencode plugin: ${e}\n`); } catch {}
      }
    })();
    return () => { stopped = true; };
  },
};
