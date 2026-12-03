// WEB-T11 criterion 7: every environment-specific value comes from build settings.

export interface Config {
  /** The API's base URL, without a trailing slash. */
  apiUrl: string;
  /** The Cognito user pool's issuer URL. */
  cognitoAuthority: string;
  cognitoClientId: string;
  /** The hosted UI's domain, without a scheme. */
  cognitoDomain: string;
}

const KEYS = {
  apiUrl: "VITE_API_URL",
  cognitoAuthority: "VITE_COGNITO_AUTHORITY",
  cognitoClientId: "VITE_COGNITO_CLIENT_ID",
  cognitoDomain: "VITE_COGNITO_DOMAIN",
} as const;

export function loadConfig(env: Record<string, unknown>): Config {
  const read = (key: string): string => {
    const value = env[key];
    if (typeof value !== "string" || value.trim() === "") {
      throw new Error(`Missing build setting ${key}. See web/.env.example.`);
    }
    return value.trim();
  };
  return {
    apiUrl: read(KEYS.apiUrl).replace(/\/+$/, ""),
    cognitoAuthority: read(KEYS.cognitoAuthority).replace(/\/+$/, ""),
    cognitoClientId: read(KEYS.cognitoClientId),
    cognitoDomain: read(KEYS.cognitoDomain).replace(/^https?:\/\//, "").replace(/\/+$/, ""),
  };
}
