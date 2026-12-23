/// <reference types="astro/client" />
interface ImportMetaEnv {
  /** The address of the service this site reads, when it isn't served by it. */
  readonly PUBLIC_API?: string;
}
