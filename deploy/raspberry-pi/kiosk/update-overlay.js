(() => {
  if (window.top !== window || location.origin !== 'http://localhost:8000') return;
  function mount() {
    if (document.getElementById('neptune-update-dialog')) return;
    const toolbar = document.querySelector('header .topdata');
    const desktop = toolbar?.querySelector('a[href="/"]');
    if (!desktop) return;
    document.querySelector('[aria-label="Review Observatory update"]')?.remove();
    const link = document.createElement('a');
    link.href = 'http://localhost:18766/';
    link.textContent = 'Updates';
    link.setAttribute('aria-label', 'Review Observatory update');
    const dialog = document.createElement('dialog');
    dialog.id = 'neptune-update-dialog';
    dialog.setAttribute('aria-label', 'Observatory Update');
    dialog.style.cssText = 'width:95vw;max-width:1250px;height:88vh;max-height:390px;' +
      'padding:0;border:1px solid #456b83;border-radius:12px;background:#0c1723;overflow:hidden';
    const frame = document.createElement('iframe');
    frame.title = 'Observatory update approval';
    frame.style.cssText = 'width:100%;height:100%;border:0;display:block';
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    dialog.appendChild(frame);
    const open = () => {
      if (dialog.open) return;
      frame.src = 'http://localhost:18766/';
      dialog.showModal();
    };
    link.onclick = event => {
      event.preventDefault();
      open();
    };
    dialog.addEventListener('close', () => {
      frame.removeAttribute('src');
      link.focus();
    });
    window.addEventListener('message', event => {
      if (event.origin === 'http://localhost:18766' && event.source === frame.contentWindow &&
          event.data?.type === 'neptune-update-close' && dialog.open) dialog.close();
    });
    toolbar.insertBefore(link, desktop);
    document.body.append(dialog);
    window.__neptuneUpdateOpen = open;
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
