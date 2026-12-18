// While a picture is being drawn, asks the server every ten seconds which of today's pictures
// are ready and shows each one as it arrives. Without JavaScript a reload shows them.
(() => {
  const EVERY_MS = 10000;
  const MAX_CHECKS = 90;
  let checks = 0;

  const rendering = () => document.querySelectorAll('.art[data-state="rendering"]');

  function show(art) {
    const picture = document.createElement('img');
    picture.className = 'picture';
    picture.src = `/images/${art.dataset.key}`;
    picture.alt = art.dataset.alt;
    art.replaceChildren(picture);
    art.dataset.state = 'ready';
  }

  function stop(art) {
    art.dataset.state = 'waiting';
    const note = art.querySelector('[data-stopped]');
    if (note) note.textContent = note.dataset.stopped;
  }

  async function check() {
    checks += 1;
    try {
      const response = await fetch('/images/status', { cache: 'no-store' });
      if (response.ok) {
        const states = await response.json();
        for (const art of rendering()) {
          const state = states[art.dataset.key];
          if (state === 'ready') show(art);
          else if (state !== 'rendering') stop(art);
        }
      }
    } catch {
      // The server did not answer this time; the next check asks again.
    }
    if (rendering().length && checks < MAX_CHECKS) setTimeout(check, EVERY_MS);
  }

  if (rendering().length) setTimeout(check, EVERY_MS);
})();
