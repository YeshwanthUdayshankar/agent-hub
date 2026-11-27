import { useEffect, useRef } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { wsUrl } from "../api";

interface Props {
  runId: string;
  onExit?: (status: string, exitCode: number | null) => void;
}

export function PtyTerminal({ runId, onExit }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const onExitRef = useRef(onExit);
  onExitRef.current = onExit;

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const term = new Terminal({
      cursorBlink: true,
      fontSize: 13,
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
      theme: {
        background: "#020617",
        foreground: "#e2e8f0",
        cursor: "#38bdf8",
      },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(el);
    fit.fit();

    const ws = new WebSocket(wsUrl(`/api/runs/${runId}/pty`));

    const sendResize = () => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "resize", rows: term.rows, cols: term.cols }));
      }
    };

    ws.onopen = () => {
      sendResize();
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data) as {
          type: string;
          data?: string;
          status?: string;
          exit_code?: number | null;
        };
        if (msg.type === "output" && msg.data) {
          term.write(msg.data);
        } else if (msg.type === "exit") {
          term.writeln(
            `\r\n\x1b[90m[Process exited with status=${msg.status} code=${msg.exit_code ?? "?"}]\x1b[0m`
          );
          onExitRef.current?.(msg.status || "failed", msg.exit_code ?? null);
        }
      } catch {
        // ignore malformed message
      }
    };

    const dataDisp = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "input", data }));
      }
    });

    const onResize = () => {
      fit.fit();
      sendResize();
    };
    window.addEventListener("resize", onResize);

    return () => {
      window.removeEventListener("resize", onResize);
      dataDisp.dispose();
      ws.close();
      term.dispose();
    };
  }, [runId]);

  return (
    <div
      ref={containerRef}
      className="h-[480px] w-full rounded-lg border border-slate-800 bg-slate-950 p-2 overflow-hidden"
    />
  );
}
