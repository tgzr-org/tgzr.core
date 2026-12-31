// A passing message over the page (also an org's page: only text, nothing it can answer).
(text, seconds) => {
  document.getElementById('tgzr-message')?.remove();
  const box = document.createElement('div');
  box.id = 'tgzr-message';
  box.textContent = text;
  box.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);max-width:80vw;z-index:2147483647;'
    + 'padding:10px 16px;border-radius:9px;background:#27272a;color:#e4e4e7;font:14px system-ui,sans-serif;'
    + 'border:1px solid #52525b;box-shadow:0 6px 24px #000a;pointer-events:none';
  document.body.append(box);
  setTimeout(() => box.remove(), seconds * 1000);
}
