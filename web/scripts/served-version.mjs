// WEB-T16 criterion 3: after a deploy, the dashboard CloudFront serves is the new build.
//
// Every build writes `version.json` holding the commit it was built from (GitHub Actions
// sets GITHUB_SHA; a local build says "local"). After the upload and the invalidation,
// the deploy runs this file to read `version.json` back through CloudFront and fails
// unless it names the commit just built:
//
//   node web/scripts/served-version.mjs <dashboard URL> <commit>
import { pathToFileURL } from "node:url";

export const VERSION_FILE = "version.json";

/** The contents of `version.json` for a build made with these environment variables. */
export function versionFile(env) {
  return `${JSON.stringify({ commit: env.GITHUB_SHA || "local" })}\n`;
}

/** A Vite plugin that adds `version.json` to the build. */
export function versionPlugin(env) {
  return {
    name: "froop-version-file",
    apply: "build",
    generateBundle() {
      this.emitFile({ type: "asset", fileName: VERSION_FILE, source: versionFile(env) });
    },
  };
}

/**
 * Read `version.json` from the served dashboard until it names `expected`.
 * An invalidation takes a little while to reach every edge, so a different commit,
 * an error status, or a failed request is retried, up to `attempts` reads in all.
 * Resolves with the number of reads it took; rejects once the reads run out.
 */
export async function checkServedVersion({
  siteUrl,
  expected,
  fetchImpl = fetch,
  attempts = 30,
  waitMs = 10_000,
  sleep = (ms) => new Promise((done) => setTimeout(done, ms)),
  log = () => {},
}) {
  if (!siteUrl || !expected) throw new Error("usage: served-version.mjs <dashboard URL> <commit>");
  const url = `${siteUrl.replace(/\/+$/, "")}/${VERSION_FILE}`;
  let last = "nothing read yet";
  for (let read = 1; read <= attempts; read += 1) {
    try {
      const response = await fetchImpl(url, { cache: "no-store", signal: AbortSignal.timeout(10_000) });
      if (response.ok) {
        const served = (await response.json())?.commit;
        if (served === expected) return read;
        last = `commit ${JSON.stringify(served)}`;
      } else {
        last = `status ${response.status}`;
      }
    } catch (error) {
      last = `request failed: ${error instanceof Error ? error.message : String(error)}`;
    }
    log(`read ${read} of ${attempts}: ${last}`);
    if (read < attempts) await sleep(waitMs);
  }
  throw new Error(`${url} still serves ${last}, not commit ${expected}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [siteUrl, expected] = process.argv.slice(2);
  checkServedVersion({ siteUrl, expected, log: (line) => console.log(line) }).then(
    (reads) => console.log(`The dashboard serves commit ${expected} (read ${reads}).`),
    (error) => {
      console.error(error.message);
      process.exit(1);
    },
  );
}
