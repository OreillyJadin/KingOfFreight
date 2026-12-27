import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Building2, Mail, Monitor, Truck, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api } from "../api";
import { Badge, Button, Card, Field, Input, Select, Textarea } from "../components/ui";
import type { BadgeTone } from "../components/ui";
import type { BotRoom, BotWorker, NewBotTask } from "../types";
import { formatClock } from "../utils";

const rooms = {
  email: { label: "Email Room", Icon: Mail },
  truckstop: { label: "TruckStop Room", Icon: Truck },
  kof: { label: "KOF Room", Icon: Building2 },
  idle: { label: "Idle Lounge", Icon: Bot },
};
const dispatchRooms: BotRoom[] = ["email", "truckstop", "kof"];
const roomKeys = [...dispatchRooms, "idle"] as const;
const tones: Record<string, BadgeTone> = {
  online: "ok", working: "accent", paused: "warn", waiting_approval: "warn", offline: "neutral",
  queued: "neutral", running: "accent", awaiting_approval: "warn", approved: "info",
  completed: "ok", failed: "danger", cancelled: "neutral",
};
const initialTask: NewBotTask = { room: "email", title: "", instructions: "", requires_approval: true };

type Control = (
  action: { kind: "worker"; id: string; paused: boolean } |
  { kind: "task"; id: number; decision: "approve" | "reject" }
) => void;

function StatusBadge({ status }: { status: string }) {
  return <Badge tone={tones[status]} className="capitalize">{status.replaceAll("_", " ")}</Badge>;
}

function screenshot(worker: BotWorker) {
  return worker.screenshot_b64 ? `data:image/jpeg;base64,${worker.screenshot_b64}` : null;
}

function WorkerControls({ worker, control, busy }: { worker: BotWorker; control: Control; busy: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button
        size="sm"
        variant="secondary"
        disabled={busy || worker.status === "offline"}
        onClick={() => control({ kind: "worker", id: worker.id, paused: worker.status !== "paused" })}
      >
        {worker.status === "paused" ? "Resume" : "Pause"}
      </Button>
      {worker.vnc_url && (
        <a className="text-sm font-semibold text-accent-ink hover:underline" href={worker.vnc_url} target="_blank" rel="noreferrer">
          Open VNC
        </a>
      )}
    </div>
  );
}

function ScreenshotDialog({ worker, onClose, control, busy }: {
  worker: BotWorker; onClose: () => void; control: Control; busy: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const src = screenshot(worker);
  return (
    <dialog
      ref={dialog}
      aria-labelledby="bot-screenshot-title"
      className="w-[min(94vw,64rem)] rounded-2xl border border-line bg-surface p-4 text-fg backdrop:bg-black/70"
      onClose={onClose}
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id="bot-screenshot-title" className="text-lg font-bold">{worker.name} · Screen</h2>
        <Button variant="ghost" size="sm" aria-label="Close screenshot" onClick={() => dialog.current?.close()}>
          <X className="h-4 w-4" />
        </Button>
      </div>
      {src ? <img src={src} alt={`Latest screen from ${worker.name}`} className="my-3 max-h-[70vh] w-full rounded-xl object-contain" /> :
        <p className="py-6 text-sm text-muted">No screenshot available.</p>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-muted">{formatClock(worker.screenshot_at, "No capture time")}</span>
        <WorkerControls worker={worker} control={control} busy={busy} />
      </div>
    </dialog>
  );
}

export default function BotRooms() {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState(initialTask);
  const [screenId, setScreenId] = useState<string | null>(null);
  const state = useQuery({
    queryKey: ["bots", "state"],
    queryFn: () => api.botState(),
    refetchInterval: 2_500,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["bots"] });
  const dispatch = useMutation({
    mutationFn: api.createBotTask,
    onSuccess: () => {
      setDraft(initialTask);
      return refresh();
    },
  });
  const controls = useMutation({
    mutationFn: async (action: Parameters<Control>[0]) => {
      if (action.kind === "worker") await api.setBotPaused(action.id, action.paused);
      else await api.decideBotTask(action.id, action.decision);
    },
    onSettled: refresh,
  });
  const workers = state.data?.workers ?? [];
  const tasks = state.data?.tasks ?? [];
  const approvals = tasks.filter(task => task.status === "awaiting_approval");
  const selectedWorker = workers.find(worker => worker.id === screenId);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const title = draft.title.trim();
    const instructions = draft.instructions.trim();
    if (title && instructions) dispatch.mutate({ ...draft, title, instructions });
  }

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 sm:p-6">
      <header>
        <p className="text-xs font-bold uppercase tracking-widest text-accent-ink">Freight operations</p>
        <h1 className="mt-1 text-3xl font-bold text-fg">Bot Rooms</h1>
        <p className="mt-1 text-sm text-fg-2">Watch workers move between rooms, dispatch tasks, and review drafts. The provided worker runs in simulation only.</p>
      </header>
      {state.isPending && <p className="text-sm text-muted" role="status">Loading rooms…</p>}
      {state.isError && <p className="text-sm text-danger-ink" role="alert">Could not refresh rooms: {state.error.message}</p>}
      {controls.error && <p className="text-sm text-danger-ink" role="alert">{controls.error.message}</p>}
      <section aria-label="Rooms floorplan" className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {roomKeys.map(room => {
          const { label, Icon } = rooms[room];
          const occupants = workers.filter(worker => worker.room === room);
          return (
            <Card as="section" key={room} className="min-h-36 p-4">
              <h2 className="flex items-center gap-2 font-bold text-fg"><Icon className="h-4 w-4 text-accent-ink" />{label}</h2>
              {occupants.length === 0 && <p className="mt-5 text-sm text-muted">No bots in this room.</p>}
              <div className="mt-3 space-y-3">
                {occupants.map(worker => {
                  const src = screenshot(worker);
                  return (
                    <article key={worker.id} className="grid gap-3 rounded-xl border border-line bg-surface-2 p-3 lg:grid-cols-[1fr_9rem]">
                      <div className="min-w-0 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="break-words font-semibold text-fg">{worker.name}</h3>
                          <StatusBadge status={worker.status} />
                        </div>
                        {worker.host && <p className="break-words text-xs text-muted">{worker.host}</p>}
                        <p className="break-words text-sm text-fg-2">{worker.current_action ?? "No current action"}</p>
                        <WorkerControls worker={worker} control={controls.mutate} busy={controls.isPending} />
                      </div>
                      {src ? (
                        <button type="button" className="overflow-hidden rounded-lg border border-line bg-bg hover:border-accent" onClick={() => setScreenId(worker.id)} aria-label={`Expand ${worker.name} screenshot`}>
                          <img src={src} alt="" className="aspect-video w-full object-contain" />
                        </button>
                      ) : (
                        <span className="flex min-h-16 items-center justify-center gap-1 rounded-lg border border-dashed border-line text-xs text-muted">
                          <Monitor className="h-4 w-4" /> No screenshot
                        </span>
                      )}
                    </article>
                  );
                })}
              </div>
            </Card>
          );
        })}
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card as="section" className="space-y-3 p-4">
          <h2 className="flex items-center gap-2 font-bold text-fg">Pending Approvals <Badge tone="warn">{approvals.length}</Badge></h2>
          {approvals.length === 0 && <p className="text-sm text-muted">No drafts waiting for approval.</p>}
          {approvals.map(task => (
            <article key={task.id} className="space-y-2 rounded-xl border border-line bg-surface-2 p-3">
              <h3 className="font-semibold text-fg">{task.title}</h3>
              <p className="text-xs text-muted">{rooms[task.room].label} · Task #{task.id}</p>
              <p className="whitespace-pre-wrap break-words text-sm text-fg-2">{task.draft_preview ?? "No draft preview."}</p>
              <div className="flex gap-2">
                <Button size="sm" disabled={controls.isPending} onClick={() => controls.mutate({ kind: "task", id: task.id, decision: "approve" })}>Approve</Button>
                <Button size="sm" variant="danger" disabled={controls.isPending} onClick={() => controls.mutate({ kind: "task", id: task.id, decision: "reject" })}>Reject</Button>
              </div>
            </article>
          ))}
        </Card>
        <Card as="section" className="space-y-3 p-4">
          <h2 className="font-bold text-fg">Dispatch Task</h2>
          <form onSubmit={submit} className="space-y-3">
            <Field label="Room" htmlFor="bot-room">
              <Select id="bot-room" value={draft.room} onChange={event => setDraft({ ...draft, room: event.target.value as BotRoom })}>
                {dispatchRooms.map(room => <option key={room} value={room}>{rooms[room].label}</option>)}
              </Select>
            </Field>
            <Field label="Title" htmlFor="bot-title">
              <Input id="bot-title" value={draft.title} maxLength={255} required onChange={event => setDraft({ ...draft, title: event.target.value })} />
            </Field>
            <Field label="Instructions" htmlFor="bot-instructions">
              <Textarea id="bot-instructions" value={draft.instructions} maxLength={16000} rows={3} required onChange={event => setDraft({ ...draft, instructions: event.target.value })} />
            </Field>
            <label className="flex items-center gap-2 text-sm text-fg-2">
              <input type="checkbox" checked={draft.requires_approval} onChange={event => setDraft({ ...draft, requires_approval: event.target.checked })} />
              Require approval before completion
            </label>
            {dispatch.error && <p className="text-sm text-danger-ink" role="alert">{dispatch.error.message}</p>}
            <Button type="submit" loading={dispatch.isPending} disabled={!draft.title.trim() || !draft.instructions.trim()}>Queue task</Button>
          </form>
        </Card>
      </div>

      <section aria-label="Live Activity and Task Queue" className="grid gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <h2 className="mb-3 font-bold text-fg">Live Activity</h2>
          {!state.data?.logs.length && <p className="text-sm text-muted">No activity yet.</p>}
          <ul className="max-h-96 divide-y divide-line overflow-y-auto">
            {state.data?.logs.map(log => (
              <li key={log.id} className="py-2 text-sm">
                <p className="break-words text-fg-2">{log.message}</p>
                <p className="mt-1 text-xs text-muted">{formatClock(log.created_at)} · {rooms[log.room].label} · {log.worker_id ?? "System"} · {log.level}</p>
              </li>
            ))}
          </ul>
        </Card>
        <Card className="p-4">
          <h2 className="mb-3 font-bold text-fg">Task Queue</h2>
          {tasks.length === 0 && <p className="text-sm text-muted">No tasks have been dispatched.</p>}
          <ul className="max-h-96 divide-y divide-line overflow-y-auto">
            {tasks.map(task => (
              <li key={task.id} className="py-2 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="break-words font-semibold text-fg">{task.title}</p>
                  <div className="flex items-center gap-2">
                    <StatusBadge status={task.status} />
                    {task.status === "queued" && <Button size="sm" variant="ghost" disabled={controls.isPending} onClick={() => controls.mutate({ kind: "task", id: task.id, decision: "reject" })}>Cancel</Button>}
                  </div>
                </div>
                <p className="text-xs text-muted">{rooms[task.room].label} · Task #{task.id}{task.worker_id && ` · ${task.worker_id}`}</p>
                {(task.result_summary || task.error_message) && <p className="mt-1 break-words text-sm text-fg-2">{task.error_message ?? task.result_summary}</p>}
              </li>
            ))}
          </ul>
        </Card>
      </section>
      {selectedWorker && <ScreenshotDialog worker={selectedWorker} onClose={() => setScreenId(null)} control={controls.mutate} busy={controls.isPending} />}
    </div>
  );
}
