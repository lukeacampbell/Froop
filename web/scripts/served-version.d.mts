// Types for served-version.mjs, so vite.config.ts and the tests can import it.
import type { Plugin } from "vite";

type Env = Record<string, string | undefined>;

export const VERSION_FILE: string;
export function versionFile(env: Env): string;
export function versionPlugin(env: Env): Plugin;
export function checkServedVersion(options: {
  siteUrl: string | undefined;
  expected: string | undefined;
  fetchImpl?: (url: string, init?: RequestInit) => Promise<{ ok: boolean; status: number; json(): Promise<unknown> }>;
  attempts?: number;
  waitMs?: number;
  sleep?: (ms: number) => Promise<void>;
  log?: (line: string) => void;
}): Promise<number>;
