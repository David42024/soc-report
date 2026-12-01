/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Public URL of the FastAPI backend when the React build is hosted on another domain. */
  readonly VITE_API_URL?: string;
}
