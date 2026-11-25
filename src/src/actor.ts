// The actor DocWriter's agent is (its first attached agent: galaxia.ts), as Galaxia's panel kit tells this page: its
// status, whether its turn is over, what it asks -- the agents.states stream's, told again on each change -- and the
// dashboard's theme, light or dark.
import { agent, agentState, onAgents, theme, onTheme as onThemeChange, type AgentState } from './galaxia';

export type Actor = AgentState;

/** The dashboard's theme, light or dark (null: not known). */
export const dashboardTheme = (): string | null => theme();

/** Called with the dashboard's theme, light or dark, each time it changes. */
export function onTheme(l: (theme: string) => void): void {
	onThemeChange(l);
}

export const current = (): Actor | null => {
	const ch = agent();
	return ch ? agentState(ch) : null;
};

/** Called on each change of the actor; the returned function stops it. */
export function onActor(l: () => void): () => void {
	return onAgents(l);
}
