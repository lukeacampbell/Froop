// WEB-T11 criterion 7.
import { describe, expect, it } from "vitest";
import { loadConfig } from "./config";

const env = {
  VITE_API_URL: "https://api.example.test/",
  VITE_COGNITO_AUTHORITY: "https://idp.example.test/pool-1/",
  VITE_COGNITO_CLIENT_ID: "client-1",
  VITE_COGNITO_DOMAIN: "https://froop.auth.example.test/",
};

describe("criterion 7: settings come from the build", () => {
  it("reads every value from the build settings", () => {
    expect(loadConfig(env)).toEqual({
      apiUrl: "https://api.example.test",
      cognitoAuthority: "https://idp.example.test/pool-1",
      cognitoClientId: "client-1",
      cognitoDomain: "froop.auth.example.test",
    });
  });

  it("has no fallback when a setting is missing", () => {
    for (const key of Object.keys(env)) {
      const partial: Record<string, unknown> = { ...env };
      delete partial[key];
      expect(() => loadConfig(partial)).toThrow(key);
      expect(() => loadConfig({ ...env, [key]: "  " })).toThrow(key);
    }
  });
});
