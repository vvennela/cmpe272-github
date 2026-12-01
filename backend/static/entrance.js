(() => {
  'use strict';

  const navigation = document.querySelector('.entrance-nav');
  const viewport = document.scrollingElement;
  const scrollLink = document.querySelector('.entrance-scroll');
  let scrollFrame = 0;

  function updateScene() {
    const distance = viewport.scrollHeight - viewport.clientHeight;
    const position = viewport.scrollTop;
    const atBottom = distance - position <= 1;
    const progress = atBottom ? 1 : Math.max(0, position / distance);
    document.body.style.setProperty('--entrance-progress', progress.toFixed(4));
    navigation.classList.toggle('is-visible', atBottom);
  }

  function cancelScroll() {
    window.cancelAnimationFrame(scrollFrame);
    scrollFrame = 0;
    document.body.classList.remove('entrance-auto-scrolling');
  }

  scrollLink?.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey
        || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    event.preventDefault();
    cancelScroll();

    const start = viewport.scrollTop;
    const target = document.getElementById('sign-in');
    const startedAt = performance.now();
    const duration = 1800;
    document.body.style.setProperty('--entrance-auto-progress', '0');
    document.body.classList.add('entrance-auto-scrolling');

    function glide(now) {
      const time = Math.min(1, (now - startedAt) / duration);
      const eased = time * time * (3 - 2 * time);
      document.body.style.setProperty('--entrance-auto-progress', eased.toFixed(4));
      const end = viewport.scrollHeight - viewport.clientHeight;
      window.scrollTo({ top: start + (end - start) * eased, behavior: 'instant' });

      if (time < 1) {
        scrollFrame = window.requestAnimationFrame(glide);
        return;
      }

      cancelScroll();
      if (location.hash !== scrollLink.hash) history.pushState(null, '', scrollLink.hash);
      target.focus({ preventScroll: true });
    }

    scrollFrame = window.requestAnimationFrame(glide);
  });

  window.addEventListener('wheel', cancelScroll, { passive: true });
  window.addEventListener('touchstart', cancelScroll, { passive: true });
  window.addEventListener('popstate', cancelScroll);
  window.addEventListener('keydown', (event) => {
    if (['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'End', 'Home', ' ', 'Escape'].includes(event.key)) {
      cancelScroll();
    }
  });

  const mission = document.querySelector('.entrance-access-copy');
  if (mission && 'IntersectionObserver' in window
      && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    mission.classList.add('is-reveal-pending');
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.intersectionRatio < 0.12) return;
      mission.classList.remove('is-reveal-pending');
      observer.disconnect();
    }, { threshold: 0.12 });
    observer.observe(mission);
  }

  document.body.classList.add('entrance-scroll-ready');
  window.addEventListener('scroll', updateScene, { passive: true });
  window.addEventListener('resize', updateScene);
  window.addEventListener('pageshow', updateScene);
  updateScene();
})();
