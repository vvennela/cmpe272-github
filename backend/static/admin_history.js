const number = new Intl.NumberFormat('en-US', {maximumFractionDigits: 1});
const shortDate = new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'});
const longDate = new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'});
const dayInMs = 86400000;

function percent(assigned, seats) {
  return seats ? (100 * assigned / seats).toFixed(1) + '%' : '—';
}

function shuttleStats(row) {
  return {
    ...row,
    rate: row.capacity ? row.assigned / row.capacity : null,
    open: row.days ? (row.capacity - row.assigned) / row.days : 0,
  };
}

function rankShuttles(rows, by) {
  const score = row => {
    if (by === 'vacancies') return row.open;
    if (row.rate === null) return -Infinity;
    return by === 'fullest' ? row.rate : -row.rate;
  };
  return rows.slice().sort((a, b) => score(b) - score(a) || a.name.localeCompare(b.name));
}

function svgNode(tag, attributes, text) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
  if (text !== undefined) node.textContent = text;
  return node;
}

function seatAxis(largest, singleDay) {
  const rough = largest / 4;
  const scale = 10 ** Math.floor(Math.log10(rough || 1));
  const step = Math.max(singleDay ? 1 : 0, scale * [1, 2, 2.5, 5, 10].find(n => n >= rough / scale));
  return {step, max: step * Math.max(1, Math.ceil(largest / step))};
}

function dateRange(days) {
  if (!days.length) return '';
  const end = longDate.format(new Date(days.at(-1).date));
  return days.length === 1 ? end : shortDate.format(new Date(days[0].date)) + ' – ' + end;
}

function clockLabel(minute) {
  const hour = Math.floor(minute / 60) % 24;
  return (hour % 12 || 12) + ':' + String(minute % 60).padStart(2, '0') + (hour < 12 ? ' AM' : ' PM');
}

function scheduleWindow(points) {
  const first = points.findIndex(point => point.shuttles > 0);
  const last = points.findLastIndex(point => point.shuttles > 0);
  const start = Math.max(0, points[first].minute - 5);
  const end = Math.min(1440, (points[last + 1]?.minute ?? 1440) + 5);
  const edge = end - start < 45 ? 5 : 15;
  const tick = [5, 10, 15, 30, 60, 120, 180, 240, 360].find(step => step >= (end - start) / 4);
  return {start: Math.floor(start / edge) * edge, end: Math.min(1440, Math.ceil(end / edge) * edge), tick};
}

export function initUtilization({api, el, renderTable}) {
  const $ = id => document.getElementById(id);
  const selector = $('history-shuttle');
  let period = [];
  let version = 0;
  let appliedFilters;
  let lastResult;
  let shuttles = [];

  function chooseShuttle(row) {
    selector.value = String(row.id);
    void load();
  }

  function shuttleButton(row, className) {
    const button = el('button', row.name, className);
    button.type = 'button';
    button.onclick = () => chooseShuttle(row);
    return button;
  }

  function labelRow(row, valueLabel) {
    const item = el('li');
    const button = shuttleButton(row, 'history-rank-button');
    const name = el('span', row.name, 'history-rank-name');
    const demoCoach = row.name.match(/^Bay Area Demo (Coach [0-9]+)$/);
    if (demoCoach) name.replaceChildren(el('span', 'Bay Area Demo ', 'history-demo-prefix'), demoCoach[1]);
    button.replaceChildren(name);
    const hub = row.hubs?.[0];
    if (hub) {
      const detail = el('small', hub, 'history-rank-hub');
      detail.title = 'Current hubs: ' + row.hubs.join(', ');
      button.append(detail);
    }
    button.setAttribute('aria-label', row.name + ', ' + valueLabel + '. View seat assignments.');
    button.setAttribute('aria-pressed', String(selector.value === String(row.id)));
    item.append(button);
    return item;
  }

  function drawBars(rows, vacancies, benchmark) {
    const chart = $('history-bars');
    const labels = $('history-bar-labels');
    chart.replaceChildren();
    labels.replaceChildren();
    $('history-highlights').hidden = !rows.length;
    if (!rows.length) return;
    const axis = vacancies ? seatAxis(Math.max(rows[0].open, benchmark, 1), period.length === 1) : {max: 100, step: 25};
    const rowHeight = 48;
    const height = rowHeight * rows.length;
    const unit = vacancies ? (period.length === 1 ? 'Open seats' : 'Average open seats per service day') : 'Assigned seats (%)';
    $('history-bars-unit').textContent = unit;
    chart.setAttribute('height', height + 24);
    chart.setAttribute('aria-label', unit + ' by shuttle. Select a shuttle name for its assignments.');
    const ticks = Math.round(axis.max / axis.step);
    for (let i = 0; i <= ticks; i++) {
      const x = (100 * i / ticks) + '%';
      chart.append(svgNode('line', {x1: x, x2: x, y1: 0, y2: height, class: 'history-gridline'}));
      const anchor = i === 0 ? 'start' : i === ticks ? 'end' : 'middle';
      chart.append(svgNode('text', {x, y: height + 17, 'text-anchor': anchor, class: 'history-tick'}, number.format(i * axis.step)));
    }
    for (const [index, row] of rows.entries()) {
      const value = vacancies ? row.open : row.rate * 100;
      const width = 100 * value / axis.max;
      const y = index * rowHeight + rowHeight / 2;
      const count = vacancies ? number.format(value) : percent(row.assigned, row.capacity);
      const valueLabel = vacancies ? count + ' open seats' : count + ' assigned';
      labels.append(labelRow(row, valueLabel));
      const group = svgNode('g', {class: 'history-bar-group'});
      const rect = svgNode('rect', {class: 'history-seat-bar', x: 0, y: y - 10, width: width + '%', height: 20, rx: 2});
      const inside = width > 65;
      const text = svgNode('text', {
        class: inside ? 'history-value inside' : 'history-value',
        x: width + '%', dx: inside ? -5 : 5, y: y + 4, 'text-anchor': inside ? 'end' : 'start',
      }, count);
      group.append(svgNode('title', {}, row.name + ' · ' + valueLabel), rect, text);
      group.addEventListener('click', () => chooseShuttle(row));
      chart.append(group);
    }
    const reference = (100 * benchmark / axis.max) + '%';
    const marker = svgNode('line', {x1: reference, x2: reference, y1: 0, y2: height, class: 'history-benchmark'});
    marker.append(svgNode('title', {}, 'Fleet average: ' + number.format(benchmark) + (vacancies ? ' open seats' : '% assigned')));
    chart.append(marker);
  }

  function renderFleetAverage(rows, vacancies) {
    const total = rows.reduce((sum, row) => ({
      assigned: sum.assigned + row.assigned, capacity: sum.capacity + row.capacity, days: sum.days + row.days,
    }), {assigned: 0, capacity: 0, days: 0});
    const caption = $('history-fleet-average');
    caption.hidden = !total.days;
    if (!total.days) return 0;
    const assigned = total.assigned / total.days;
    const open = (total.capacity - total.assigned) / total.days;
    const share = total.capacity ? 100 * total.assigned / total.capacity : 0;
    const rate = vacancies ? '' : percent(total.assigned, total.capacity) + ' utilization · ';
    caption.textContent = 'Fleet average · ' + rate + number.format(assigned) + ' assigned and ' + number.format(open) + ' open seats per shuttle per service day';
    return vacancies ? open : share;
  }

  function renderRanking() {
    const by = $('history-sort').value;
    const ranked = rankShuttles(shuttles, by);
    const vacancies = by === 'vacancies';
    const titles = {vacancies: 'Open seats by shuttle', load: 'Least-full shuttles', fullest: 'Fullest shuttles'};
    const selected = ranked.find(row => String(row.id) === selector.value);
    const scoped = Boolean(selector.value);
    $('history-ranking-title').textContent = scoped
      ? (vacancies ? 'Open seats' : 'Seat utilization') + ' · ' + selector.selectedOptions[0].text : titles[by];
    const eligible = ranked.filter(row => vacancies ? row.open > 0 : row.capacity > 0);
    const highlights = scoped ? ranked.filter(row => row === selected) : eligible.slice(0, 6);
    const benchmark = renderFleetAverage(ranked, vacancies);
    drawBars(highlights, vacancies, benchmark);
    const caption = $('history-ranking-caption');
    if (selected) caption.textContent = 'Compared with the fleet average · ' + dateRange(period);
    else if (scoped) caption.textContent = 'This shuttle had no scheduled seats in this period.';
    else if (!ranked.length) caption.textContent = 'No shuttles were scheduled in this period.';
    else if (!highlights.length) caption.textContent = 'Every scheduled seat is assigned.';
    else {
      const count = highlights.length + ' of ' + ranked.length + ' shuttles';
      const range = vacancies && highlights.length === eligible.length ? count + ' with open seats' : count + ' shown';
      caption.textContent = range + ' · ' + dateRange(period);
    }
    renderTable($('history-ranking'), {
      columns: ['Shuttle', 'Service days', 'Utilization', 'Avg. open / day'],
      rows: ranked.map(row => {
        const link = shuttleButton(row, 'link-button');
        if (row.hubs?.length) link.append(el('small', 'Current hubs · ' + row.hubs.join(', '), 'history-hub-names'));
        return [link, row.days, percent(row.assigned, row.capacity), number.format(row.open)];
      }), numeric: [1, 2, 3], empty: 'No scheduled shuttles in this period.',
    });
  }

  function renderSeatShare(days) {
    const scope = selector.selectedOptions[0].textContent;
    const range = dateRange(days);
    $('history-date').textContent = [scope, range].filter(Boolean).join(' · ');
    const capacity = days.reduce((sum, row) => sum + row.capacity, 0);
    const assigned = days.reduce((sum, row) => sum + row.assigned, 0);
    const rate = percent(assigned, capacity);
    $('history-assigned').textContent = days.length ? number.format(assigned) + ' / ' + number.format(capacity) : '—';
    $('history-open').textContent = days.length ? number.format(capacity - assigned) : '—';
    $('history-rate').textContent = rate;
    const ring = $('history-donut');
    ring.classList.toggle('empty', !capacity);
    const fraction = capacity ? 100 * assigned / capacity : 0;
    ring.querySelector('.history-assigned-arc').setAttribute('stroke-dasharray', fraction + ' ' + (100 - fraction));
    ring.setAttribute('aria-label', capacity ? rate + ' assigned: ' + assigned + ' of ' + capacity + ' seats, ' +
      (capacity - assigned) + ' open. ' + $('history-date').textContent : 'No scheduled seats');
  }

  function drawDailyTrend(days) {
    const first = Date.parse(days[0].date);
    const last = Date.parse(days.at(-1).date);
    const points = $('history-chart').querySelector('.history-points');
    const line = [];
    let previous = null;
    points.replaceChildren();
    for (const row of days) {
      if (!row.capacity) continue;
      const date = Date.parse(row.date);
      const x = 100 * (date - first) / (last - first);
      const y = 100 * (1 - row.assigned / row.capacity);
      const continuous = previous !== null && date - previous === dayInMs;
      line.push((continuous ? 'L' : 'M') + x + ' ' + y);
      previous = date;
      const dot = el('span');
      dot.style.left = x + '%';
      dot.style.top = y + '%';
      dot.title = shortDate.format(date) + ' · ' + row.assigned + ' of ' + row.capacity + ' assigned (' + percent(row.assigned, row.capacity) + ')';
      points.append(dot);
    }
    $('history-chart').querySelector('.history-line').setAttribute('d', line.join(' '));
    const ticks = [first, last];
    if (last - first >= 4 * dayInMs) ticks.splice(1, 0, first + Math.round((last - first) / (2 * dayInMs)) * dayInMs);
    $('history-axis').replaceChildren(...ticks.map(date => el('span', shortDate.format(date))));
  }

  function drawSchedule(schedule) {
    const {points, peak} = schedule;
    const range = scheduleWindow(points);
    const tick = Math.max(1, Math.ceil(peak / 4));
    const top = Math.ceil(peak / tick) * tick;
    const x = minute => 100 * (minute - range.start) / (range.end - range.start);
    const y = shuttles => 100 - 100 * shuttles / top;
    const svg = $('history-schedule-svg');
    const lines = svg.querySelector('.history-schedule-gridlines');
    const labels = $('history-schedule-scale');
    labels.replaceChildren();
    lines.replaceChildren();
    for (let count = top; count >= 0; count -= tick) {
      labels.append(el('span', count));
      lines.append(svgNode('line', {x1: 0, x2: 100, y1: y(count), y2: y(count), 'vector-effect': 'non-scaling-stroke'}));
    }
    const axis = $('history-schedule-axis');
    axis.replaceChildren();
    const times = [range.start];
    for (let minute = Math.ceil(range.start / range.tick) * range.tick; minute < range.end; minute += range.tick) {
      if (minute - range.start >= range.tick / 2 && range.end - minute >= range.tick / 2) times.push(minute);
    }
    times.push(range.end);
    for (const minute of times) {
      const label = el('span', clockLabel(minute));
      label.style.left = x(minute) + '%';
      axis.append(label);
    }
    const startCount = points.findLast(point => point.minute <= range.start)?.shuttles ?? 0;
    const visible = points.filter(point => point.minute > range.start && point.minute <= range.end);
    const path = ['M0 ' + y(startCount)];
    for (const point of visible) path.push('H' + x(point.minute) + 'V' + y(point.shuttles));
    path.push('H100');
    svg.querySelector('.history-schedule-line').setAttribute('d', path.join(' '));

    const intervals = svg.querySelector('.history-schedule-intervals');
    intervals.replaceChildren();
    const steps = [{minute: range.start, shuttles: startCount}, ...visible];
    steps.forEach((point, i) => {
      const end = steps[i + 1]?.minute ?? range.end;
      const region = svgNode('rect', {x: x(point.minute), y: 0, width: x(end) - x(point.minute), height: 100, fill: 'transparent'});
      const label = clockLabel(point.minute) + ' – ' + clockLabel(end) + ' · ' + point.shuttles + (point.shuttles === 1 ? ' shuttle' : ' shuttles');
      region.append(svgNode('title', {}, label));
      intervals.append(region);
    });
    const peakTime = points.find(point => point.shuttles === peak).minute;
    const peakLabel = 'Peak of ' + peak + (peak === 1 ? ' shuttle' : ' shuttles') + ' at ' + clockLabel(peakTime);
    const scope = selector.selectedOptions[0].textContent;
    $('history-schedule-caption').textContent = scope + ' · ' + longDate.format(new Date(schedule.date)) + ' · ' + peakLabel;
    svg.setAttribute('aria-label', 'Published shuttle schedule. ' + peakLabel + ', Pacific time. Exact changes are in Scheduled shuttle counts.');
    renderTable($('history-schedule-table'), {
      columns: ['Time (Pacific)', 'Scheduled shuttles'], numeric: [1],
      rows: points.map(point => [clockLabel(point.minute) + (point.minute === 1440 ? ' (next day)' : ''), point.shuttles]),
      empty: 'No scheduled service.',
    });
  }

  function renderTrend(days, schedule) {
    const assigned = days.reduce((sum, row) => sum + row.assigned, 0);
    const capacity = days.reduce((sum, row) => sum + row.capacity, 0);
    const serviceDays = days.filter(row => row.capacity > 0);
    const scope = selector.selectedOptions[0].textContent;
    const metric = serviceDays.length > 1 ? ' weighted average utilization' : ' of seats assigned';
    $('history-summary').textContent = capacity
      ? percent(assigned, capacity) + metric + ' · ' + scope + ' · ' + serviceDays.length + (serviceDays.length === 1 ? ' service day' : ' service days')
      : 'No scheduled seats in this period.';
    const chart = $('history-chart');
    chart.hidden = serviceDays.length < 2;
    const timetable = $('history-schedule-chart');
    const hasSchedule = schedule?.peak > 0 && schedule.points.some(point => point.shuttles > 0);
    timetable.hidden = !chart.hidden || !hasSchedule;
    chart.closest('section').classList.toggle('history-compact', chart.hidden && timetable.hidden);
    $('history-trend-title').textContent = chart.hidden ? 'Daily records' : 'Seat utilization over time';
    if (!timetable.hidden) {
      $('history-trend-title').textContent = 'Shuttles scheduled through the day';
      drawSchedule(schedule);
    }
    $('history-summary').classList.toggle('history-average-key', !chart.hidden);
    if (!chart.hidden) {
      drawDailyTrend(days);
      const marker = chart.querySelector('.history-trend-average');
      const height = 100 - 100 * assigned / capacity;
      marker.setAttribute('y1', height);
      marker.setAttribute('y2', height);
    }
    const note = $('history-trend-note');
    const hasGaps = days.length > serviceDays.length;
    note.hidden = serviceDays.length !== 1 && (chart.hidden || !hasGaps);
    if (serviceDays.length === 1) note.textContent = 'Daily trends begin with the second service day.';
    else if (hasGaps) note.textContent = 'Gaps mark days without scheduled service';
    renderTable($('history-days-table'), {
      columns: ['Date (Pacific)', 'Scheduled seats', 'Assigned', 'Open', 'Utilization'], numeric: [1, 2, 3, 4],
      rows: days.slice().reverse().map(d => [d.date, d.capacity, d.assigned, d.capacity - d.assigned, percent(d.assigned, d.capacity)]),
      empty: 'No utilization history in this period.',
    });
  }

  async function load() {
    const token = ++version;
    const selected = selector.value;
    const selectedName = selector.selectedOptions[0]?.text;
    const params = new URLSearchParams({days: $('history-days').value});
    if (selected) params.set('shuttle', selected);
    const results = $('history-results');
    generate.disabled = !appliedFilters || selected !== appliedFilters.shuttle || params.get('days') !== appliedFilters.days;
    if (generate.disabled) showFormats(false);
    results.setAttribute('aria-busy', 'true');
    $('history-status').textContent = results.hidden ? 'Loading seat history…' : '';
    try {
      const result = await api('/api/admin/analytics/utilization?' + params);
      if (token !== version) return;
      const signature = JSON.stringify([params.toString(), result]);
      if (lastResult === signature) return;
      period = result.trend;
      shuttles = result.shuttles.map(shuttleStats);
      selector.replaceChildren(new Option('All shuttles', ''));
      shuttles.slice().sort((a,b) => a.name.localeCompare(b.name)).forEach(row => selector.add(new Option(row.name, row.id)));
      if (selected && !shuttles.some(row => String(row.id) === selected)) selector.add(new Option(selectedName, selected));
      selector.value = selected;
      renderSeatShare(result.trend);
      renderTrend(result.trend, result.schedule);
      renderRanking();
      lastResult = signature;
      appliedFilters = {shuttle: selected, days: params.get('days')};
      results.hidden = false;
      $('history-status').textContent = '';
    } catch (error) {
      if (token !== version) return;
      if (appliedFilters) {
        selector.value = appliedFilters.shuttle;
        $('history-days').value = appliedFilters.days;
      }
      $('history-status').textContent = error.message;
    } finally {
      if (token === version) {
        results.setAttribute('aria-busy', 'false');
        generate.disabled = !appliedFilters;
      }
    }
  }
  const generate = $('generate-fleet-report');
  const formats = $('report-formats');

  function showFormats(open) {
    generate.setAttribute('aria-expanded', String(open));
    formats.hidden = !open;
  }

  generate.onclick = () => {
    const params = new URLSearchParams({days: appliedFilters.days});
    if (appliedFilters.shuttle) params.set('shuttle', appliedFilters.shuttle);
    for (const link of formats.querySelectorAll('a')) link.search = params.toString();
    showFormats(formats.hidden);
  };
  formats.addEventListener('click', () => {
    showFormats(false);
    generate.focus({preventScroll: true});
  });
  document.addEventListener('click', event => {
    if (!event.target.closest('.report-export')) showFormats(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !formats.hidden) {
      showFormats(false);
      generate.focus({preventScroll: true});
    }
  });
  $('history-days').onchange = load;
  selector.onchange = load;
  $('history-sort').onchange = renderRanking;
  $('history-refresh').onclick = load;
  document.addEventListener('shuttlescope:tabshown', e => { if (e.detail.panel === $('analytics')) void load(); });
  function refreshVisible() {
    if (!document.hidden && !$('analytics').hidden && $('history-results').getAttribute('aria-busy') !== 'true') void load();
  }
  window.setInterval(refreshVisible, 15000);
  document.addEventListener('visibilitychange', refreshVisible);
  if (!$('analytics').hidden) void load();
}
