/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MAPBOX_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

declare module '*.yml' {
  const data: unknown
  export default data
}

declare module '*.yaml' {
  const data: unknown
  export default data
}

declare module '@config' {
  const data: unknown
  export default data
}
