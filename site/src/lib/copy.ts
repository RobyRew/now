// The copy buttons of Code.astro. The button says what happened for two seconds.
document.addEventListener('click', async (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>('[data-copy]');
  const text = button?.closest('[data-code]')?.querySelector('pre')?.textContent;
  if (!button || !text) return;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = 'Copied';
  } catch {
    // No clipboard on plain http: select the text, so one keystroke copies it.
    const range = document.createRange();
    range.selectNodeContents(button.closest('[data-code]')!.querySelector('pre')!);
    getSelection()?.removeAllRanges();
    getSelection()?.addRange(range);
    button.textContent = 'Selected';
  }
  setTimeout(() => (button.textContent = 'Copy'), 2000);
});
