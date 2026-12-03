// WEB-T11 criteria 1, 2, 6: sign-in through the Cognito hosted UI with oidc-client-ts
// (WEB-002, WEB-014). Authorization code flow with PKCE; no token ever goes in a URL.
import { UserManager, WebStorageStateStore, type INavigator, type UserManagerSettings } from "oidc-client-ts";
import type { Config } from "./config";

export interface Auth {
  /** The access token of the signed-in student, or null. */
  getAccessToken(): Promise<string | null>;
  /** True when the current URL is the hosted UI's redirect back to the dashboard. */
  isCallback(): boolean;
  /** Finish sign-in after the redirect. Returns the hash the student was on before. */
  completeSignIn(): Promise<string>;
  /** Send the student to the hosted UI. `returnTo` is the hash to come back to. */
  signIn(returnTo: string): Promise<void>;
  /** Forget the tokens and send the student to the hosted UI's sign-out. */
  signOut(): Promise<void>;
}

export interface AuthDeps {
  /** How the browser leaves the page. Replaced in tests. */
  navigate?: (url: string) => void;
  storage?: Storage;
  /** Extra oidc-client-ts settings, used in tests to supply endpoint metadata. */
  settings?: Partial<UserManagerSettings>;
}

interface SignInState {
  returnTo: string;
}

export function createAuth(config: Config, deps: AuthDeps = {}): Auth {
  const navigate = deps.navigate ?? ((url: string) => window.location.assign(url));
  const storage = deps.storage ?? window.sessionStorage;
  const redirectUri = `${window.location.origin}/`;

  const redirectNavigator: INavigator = {
    prepare: async () => ({
      navigate: async ({ url }) => {
        navigate(url);
        return { url };
      },
      close: () => undefined,
    }),
    callback: async () => undefined,
  };

  const manager = new UserManager(
    {
      authority: config.cognitoAuthority,
      client_id: config.cognitoClientId,
      redirect_uri: redirectUri,
      response_type: "code",
      scope: "openid email",
      // Tokens live in sessionStorage: gone when the tab closes, never in the URL.
      userStore: new WebStorageStateStore({ store: storage }),
      stateStore: new WebStorageStateStore({ store: storage }),
      automaticSilentRenew: false,
      loadUserInfo: false,
      ...deps.settings,
    },
    redirectNavigator,
  );

  let callback: Promise<string> | null = null;

  return {
    async getAccessToken() {
      const user = await manager.getUser();
      return user && !user.expired ? user.access_token : null;
    },

    isCallback() {
      const params = new URLSearchParams(window.location.search);
      return params.has("state") && (params.has("code") || params.has("error"));
    },

    completeSignIn() {
      // React's StrictMode starts the page twice in development. The one-time code can
      // be exchanged only once, so a second call shares the first call's result.
      callback ??= (async () => {
        try {
          const user = await manager.signinCallback(window.location.href);
          const state = user?.state as SignInState | undefined;
          return typeof state?.returnTo === "string" ? state.returnTo : "";
        } finally {
          // Take the one-time code and state out of the address bar and the history.
          window.history.replaceState(null, "", window.location.pathname);
        }
      })();
      return callback;
    },

    async signIn(returnTo: string) {
      const state: SignInState = { returnTo };
      await manager.signinRedirect({ state });
    },

    async signOut() {
      await manager.removeUser();
      await manager.clearStaleState();
      // Cognito's hosted UI has its own sign-out address, which isn't in its OIDC metadata.
      const query = new URLSearchParams({ client_id: config.cognitoClientId, logout_uri: redirectUri });
      navigate(`https://${config.cognitoDomain}/logout?${query.toString()}`);
    },
  };
}
