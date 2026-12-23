/** Where the API is: '' when the service itself serves this page, its address on GitHub Pages. */
export const API: string = (import.meta.env.PUBLIC_API ?? '').replace(/\/$/, '');
export const SOURCE = 'https://github.com/RobyRew/now';

const base = import.meta.env.BASE_URL.replace(/\/$/, '');
/** An address inside this site, whatever folder it is served from. */
export const href = (path: string): string => `${base}${path}`;
/** The address people would type for the API. Only for code that runs in the browser. */
export const apiUrl = (path = ''): string => `${API || location.origin}${path}`;
