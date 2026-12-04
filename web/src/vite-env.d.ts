/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional FastAPI origin (e.g. https://vn-market-risk-api.onrender.com). Empty = same origin. */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
