// Where this DocWriter's backend is, /api/w/<gatherer>/<instance> on the app's origin (index.html sets it): what
// Galaxia knows it by -- its folder, its actor -- and every request of its page goes under.
export const base: string = (globalThis as { __dwBase?: string }).__dwBase ?? '';
