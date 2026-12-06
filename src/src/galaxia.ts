// Galaxia's panel kit (/_galaxia/galaxia.js, which index.html loads from the app's own origin; its types are Galaxia's
// frontend/packages/kit/galaxia.d.ts): this page's one way to Galaxia around it -- `Galaxia.connect()`'s object,
// bound to this DocWriter's instance. `connectGalaxia` once, first (main.ts); then:
//   galaxia()        the object: its agents' calls (send, answer, interrupt, transcript), its tools' (tools.handle),
//                    its backend's requests (request: its JSON answer; refused, an Error with the backend's words),
//                    its settings as the user changes them (settings.onChange)
//   agent()          this DocWriter's agent: the first attached to it (the one started with it) -- asked once as the
//                    page connects, then as its backend tells its panels, each time one is attached or detached
//                    ({agents: [...]}: backend.py)
//   agentState(ch)   what an attached agent is doing ({status, turn_over, asking, failing, stopped, name}), as the
//                    agents.states stream says -- followed again once it has ended (the platform restarted, say)
//   onAgents(cb)     cb on each change of either
//   theme(), onTheme(cb)   the platform's theme, light or dark (ui.theme): what it is, and cb on each change after
//   onMessage(cb)    what its backend tells its panels (ui.onMessage: panels.tell)
export interface AgentState {
	channel?: string; status?: string; turn_over?: boolean; name?: string | null;
	asking?: {
		call: string; harness?: string; questions?: Array<{ question: string; options?: Array<{ label: string }> }>;
	} | null;
	failing?: { text?: string } | null; stopped?: { kind: string } | null;
}

/** A call's answer that comes as a stream (galaxia.d.ts's GalaxiaStream): what of it this page uses. */
interface Stream<T> {
	on(fn: (item: T) => void): Stream<T>;
	close(): void;
	readonly done: Promise<Error | null>;
}

/** galaxia.request's options (galaxia.d.ts's GalaxiaRequestOptions): what of them this page uses. */
export interface RequestOptions {
	query?: Record<string, string>;
	keepalive?: boolean;
}

/** The object `Galaxia.connect()` gives (galaxia.d.ts's Galaxia): what of it this page uses. */
export interface Kit {
	readonly instance: { app: string; group: string; id: string; folder: string | null };
	/** Its backend's request `path` for this DocWriter (a body: POST) -> its JSON answer; refused, an Error. */
	request<T = any>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
	readonly settings: { onChange(fn: (settings: Record<string, unknown>) => void): void };
	readonly agents: {
		attached(): Promise<unknown[]>;
		states(each: (item: { channel?: string; state?: AgentState | null }) => void): Stream<unknown>;
		send(channel: string, text: string, options?: { kind?: string; fields?: Record<string, unknown> }): Promise<unknown>;
		answer(channel: string, call: string, choice: Record<string, unknown>): Promise<unknown>;
		interrupt(channel: string): Promise<unknown>;
		transcript(channel: string, options?: { after?: number }): Promise<{ items?: any[] }>;
	};
	readonly tools: { handle(name: string, fn: (args: Record<string, unknown>) => unknown): void };
	readonly ui: {
		theme(each: (t: { mode?: string } | null) => void): Stream<unknown>;
		onMessage(each: (m: any) => void): Stream<unknown>;
	};
}

const AGAIN_MS = 2_000;             // a stream of states that ended, followed again after this

let kit: Kit | null = null;
let attached: string[] = [];
const states = new Map<string, AgentState>();
const agentListeners = new Set<() => void>();
const themeListeners = new Set<(theme: string) => void>();
let shownTheme: string | null = null;

const told = () => { for (const l of [...agentListeners]) l(); };

function setAttached(list: unknown): void {
	if (!Array.isArray(list)) return;
	attached = list.map(String);
	for (const ch of [...states.keys()]) if (!attached.includes(ch)) states.delete(ch);
	told();
}

/** The attached agents' states, kept as they change: the stream followed again once it ends, and who is attached
 * asked again then (what the backend told meanwhile may not have reached a page whose connection was down). */
function followStates(): void {
	const s = kit!.agents.states((it) => {
		if (!it || !it.channel) return;
		if (it.state) states.set(it.channel, it.state);
		else states.delete(it.channel);
		told();
	});
	void s.done.then(() => setTimeout(() => {
		void kit!.agents.attached().then(setAttached, () => {});
		followStates();
	}, AGAIN_MS));
}

export async function connectGalaxia(): Promise<Kit> {
	kit = await (globalThis as { Galaxia?: { connect(): Promise<Kit> } }).Galaxia!.connect();
	kit.ui.onMessage((m) => { if (m && Array.isArray(m.agents)) setAttached(m.agents); });
	setAttached(await kit.agents.attached().catch(() => []));
	followStates();
	let first = true;                              // its first item: the theme now, not a change
	kit.ui.theme((t) => {
		const mode = t && typeof t.mode === 'string' ? t.mode : null;
		if (first) { first = false; shownTheme = mode; return; }
		if (!mode || mode === shownTheme) return;
		shownTheme = mode;
		for (const l of [...themeListeners]) l(mode);
	});
	return kit;
}

export const galaxia = (): Kit => kit!;

/** This DocWriter's agent: the first attached to it (the one started with it). */
export const agent = (): string => attached[0] ?? '';

/** What an attached agent is doing (null: not known yet, or not attached). */
export const agentState = (channel: string): AgentState | null => states.get(channel) ?? null;

/** Called on each change of who is attached, or of an attached agent's state; the returned function stops it. */
export function onAgents(l: () => void): () => void {
	agentListeners.add(l);
	return () => agentListeners.delete(l);
}

/** The platform's theme, light or dark (null: not known). */
export const theme = (): string | null => shownTheme;

/** Called with the platform's theme, light or dark, each time it changes. */
export function onTheme(l: (theme: string) => void): void {
	themeListeners.add(l);
}

/** Called with each message its backend tells its panels. */
export function onMessage(l: (m: any) => void): void {
	kit!.ui.onMessage(l);
}
