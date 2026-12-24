// Small helpers of the player page. Everything shown is set with textContent; nothing from the API is parsed as HTML.
export const $ = <T extends Element = HTMLElement>(selector: string, root: ParentNode = document): T => root.querySelector<T>(selector)!;
export const text = (selector: string, value: string, root: ParentNode = document): void => {
  const element = $(selector, root);
  if (element.textContent !== value) element.textContent = value;
};
export const copy = (id: string): HTMLElement => $<HTMLTemplateElement>(id).content.firstElementChild!.cloneNode(true) as HTMLElement;

export function make<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, ...children: (Node | string)[]): HTMLElementTagNameMap[K] {
  const element = Object.assign(document.createElement(tag), props);
  element.append(...children);
  return element;
}

/** A range input's value, and the filled part of its track. */
export function setRange(range: HTMLInputElement, value: number): void {
  range.value = String(value);
  range.style.setProperty('--rw-pct', `${((value - Number(range.min)) / (Number(range.max) - Number(range.min))) * 100}%`);
}
