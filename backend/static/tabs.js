/* Page tabs: a <nav data-tabs> of in-page links becomes a tab bar showing one panel at a time.
 * Each link's href names its panel (#panel-id). Without JavaScript every section stays visible.
 * The selected tab is kept in the URL hash so reloads and shared links open the same tab, and
 * any link or script that targets content inside another tab switches to that tab first. */
(() => {
  'use strict';

  const groups = [];

  function setup(bar) {
    const tabs = [...bar.querySelectorAll('a[href^="#"]')];
    const panels = tabs.map((tab) => document.getElementById(tab.hash.slice(1)));
    if (!tabs.length || panels.some((panel) => !panel)) return;

    bar.setAttribute('role', 'tablist');
    tabs.forEach((tab, index) => {
      const panel = panels[index];
      tab.id = tab.id || `tab-${panel.id}`;
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', panel.id);
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      panel.dataset.tabPanel = '';
    });

    const group = {
      panels,
      select(index, { focus = false, remember = true } = {}) {
        tabs.forEach((tab, i) => {
          const selected = i === index;
          tab.setAttribute('aria-selected', String(selected));
          tab.tabIndex = selected ? 0 : -1;
          panels[i].hidden = !selected;
        });
        if (focus) tabs[index].focus({preventScroll: true});
        if (remember && location.hash !== `#${panels[index].id}`) {
          history.replaceState(null, '', `#${panels[index].id}`);
        }
        // Maps and other size-dependent widgets re-measure once their panel is visible,
        // and widgets that load lazily start when their tab is first opened.
        window.dispatchEvent(new Event('resize'));
        document.dispatchEvent(new CustomEvent('shuttlescope:tabshown', { detail: { panel: panels[index] } }));
      },
    };

    bar.addEventListener('click', (event) => {
      const tab = event.target.closest('[role="tab"]');
      if (!tab) return;
      event.preventDefault();
      group.select(tabs.indexOf(tab));
    });
    bar.addEventListener('keydown', (event) => {
      const current = tabs.indexOf(document.activeElement);
      if (current < 0) return;
      const next = { ArrowRight: current + 1, ArrowLeft: current - 1, Home: 0, End: tabs.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      group.select((next + tabs.length) % tabs.length, { focus: true });
    });
    groups.push(group);
    return group;
  }

  /** Show whichever tab contains the element. Returns true when a hidden tab was opened. */
  function reveal(element) {
    const panel = element?.closest?.('[data-tab-panel]');
    if (!panel || !panel.hidden) return false;
    const group = groups.find((item) => item.panels.includes(panel));
    group?.select(group.panels.indexOf(panel));
    return Boolean(group);
  }

  function openFromHash() {
    const target = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    for (const group of groups) {
      const index = target ? group.panels.findIndex((panel) => panel === target || panel.contains(target)) : -1;
      group.select(Math.max(index, 0), { remember: false });
    }
    if (target && !target.matches('[data-tab-panel]')) target.scrollIntoView({ block: 'start' });
  }

  document.querySelectorAll('nav[data-tabs]').forEach(setup);
  openFromHash();
  window.addEventListener('hashchange', openFromHash);
  // In-page links elsewhere on the page (summary cards, skip links) open their target's tab first.
  document.addEventListener('click', (event) => {
    const link = event.target.closest?.('a[href^="#"]');
    if (!link || link.closest('[role="tablist"]') || link.hash.length < 2) return;
    reveal(document.getElementById(decodeURIComponent(link.hash.slice(1))));
  });

  window.ShuttleScopeTabs = { reveal };
})();
