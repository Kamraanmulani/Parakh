// The only transport in real builds: same-origin fetch to the application's own API.
export const transportLabel: string | null = null;

export const transport: typeof fetch = (input, init) => fetch(input, init);
