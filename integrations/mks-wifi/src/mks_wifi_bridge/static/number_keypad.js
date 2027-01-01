// Shared touchscreen keypad. Editing a draft never applies an action.
const keys = ['1','2','3','backspace','4','5','6','minus','7','8','9','plus','clear','0','apply'];
const labels = {backspace:'⌫',minus:'−',plus:'+',clear:'Clear',apply:'Apply'};

export function fillIntegerKeys(grid) {
  grid.replaceChildren();
  for (const key of keys) {
    const button = document.createElement('button');
    button.type = 'button'; button.dataset.key = key;
    button.textContent = labels[key] || key;
    if (key === 'backspace') button.setAttribute('aria-label', 'Backspace');
    grid.append(button);
  }
}

export function editIntegerDraft(draft, fresh, key, minimum, maximum) {
  if (fresh && /^\d$/.test(key)) draft = '';
  if (key === 'clear') draft = '';
  else if (key === 'backspace') draft = draft.slice(0, -1);
  else if (key === 'minus' || key === 'plus')
    draft = String(Math.max(minimum, Math.min(maximum, Number(draft || 0) + (key === 'plus' ? 1 : -1))));
  else if (/^\d$/.test(key))
    draft = (draft + key).replace(/^0+(?=\d)/, '').slice(0, String(maximum).length);
  return {draft, fresh:false};
}
