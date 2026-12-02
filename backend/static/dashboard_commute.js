(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, text, number, time, request, mapState } = ctx;

  // Authenticated employee profile, home address, and multimodal commute planner.
  function initCommutePlanner() {
    const commutePanel = $('commute-panel');
    if (!commutePanel || commutePanel.dataset.authenticated !== 'true') return;

    const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
    $('commute-guest-note').hidden = true;
    $('commute-authenticated').hidden = false;

    // Populate the signed-in employee's home coordinates, assignment summary, and nearby hubs.
    function renderEmployeeState(profile) {
      if ($('profile-name-input') && profile.user) $('profile-name-input').value = profile.user.name || '';
      if ($('profile-email-input') && profile.user) $('profile-email-input').value = profile.user.email || '';
      $('home-address-input').value = profile.home?.address || '';
      $('home-lat-input').value = profile.home?.latitude ?? '';
      $('home-lng-input').value = profile.home?.longitude ?? '';
      const workplace = profile.office || profile.company;
      $('commute-company-destination').textContent = workplace
        ? `Work destination: ${workplace.name} — ${workplace.address}`
        : 'Work destination is not configured by an administrator yet.';

      // Nearest in-service hub to the saved home, shown here and at the top of the hub list.
      const nearest = profile.nearestHub;
      ctx.state.homeNearest = nearest || null;
      const nearestBox = $('home-nearest-hub');
      if (nearestBox) {
        nearestBox.replaceChildren();
        if (nearest) {
          nearestBox.append(text('p', `${nearest.name} · ${number.format(nearest.distanceKm)} km from home`));
          if (nearest.routes?.length) {
            const first = nearest.routes[0];
            nearestBox.append(text('p', `Next shuttle ${first.departureTime}–${first.arrivalTime} · ${first.availableSeats} seats open`, 'muted'));
          }
          const show = text('button', 'Show on map', 'button secondary compact');
          show.type = 'button';
          show.addEventListener('click', () => {
            window.ShuttleScopeTabs?.reveal($('workspace'));
            ctx.selectHub(String(nearest.id));
          });
          nearestBox.append(show);
        } else {
          nearestBox.append(text('p', 'Save your home address to see it.', 'muted'));
        }
      }
      if (nearest && $('nearest-hub-card')?.hidden) ctx.showNearestHub('Nearest to your home', nearest.id, nearest.distanceKm);

      const assignBox = $('employee-assignment');
      assignBox.replaceChildren();
      if (profile.assignedHub || profile.assignedRoute) {
        if (profile.assignedHub) {
          assignBox.append(text('p', `Assigned pickup hub: ${profile.assignedHub.name} (${profile.assignedHub.address})`));
        }
        if (profile.assignedRoute) {
          const route = profile.assignedRoute;
          assignBox.append(text('p', `Assigned route: ${route.name} · ${route.shuttleName || 'Shuttle ' + route.shuttleId}`));
          const departure = route.pickupDepartureTime ? time(route.pickupDepartureTime) : 'Time unavailable';
          assignBox.append(text('p', `Your pickup departure: ${departure}`));
          assignBox.append(text('p', `Expected office arrival: ${time(route.arrivalTime)}${route.destinationName ? ' · ' + route.destinationName : ''}`));
          assignBox.append(text('p', `${route.availableSeats} seats available`));
        }
        if (profile.assignedRoute?.isActive === false || profile.assignedHub?.isActive === false) {
          assignBox.append(text('p', 'Suspended by your administrator.', 'field-error'));
        }
      } else {
        assignBox.append(text('p', 'No shuttle route assigned yet.'));
      }

      const nearbyBox = $('employee-nearby-hubs');
      if (!nearbyBox) return; // The pickup tab already lists hubs.
      nearbyBox.replaceChildren();
      if (profile.nearbyHubs?.length) {
        nearbyBox.append(text('h4', 'Nearby configured pickup hubs'));
        profile.nearbyHubs.slice(0, 4).forEach((hub) => {
          const card = text('article', '', 'admin-card');
          const distLabel = hub.distanceKm !== null ? `${number.format(hub.distanceKm)} km away` : 'Save coordinates to compute distance';
          card.append(text('strong', `${hub.name} · ${distLabel}`), text('p', hub.address, 'muted'));
          if (hub.routes?.length) {
            const first = hub.routes[0];
            card.append(text('p', `Next shuttle: ${first.departureTime}–${first.arrivalTime} · ${first.availableSeats} seats open`, 'muted'));
          }
          const btn = text('button', 'Select on map', 'button secondary compact');
          btn.type = 'button';
          btn.addEventListener('click', () => {
            window.ShuttleScopeTabs?.reveal($('workspace'));
            ctx.selectHub(String(hub.id));
          });
          card.append(btn);
          nearbyBox.append(card);
        });
      }
    }

    // Render ranked multimodal commute itinerary cards with leg breakdowns and map highlight controls.
    function renderItineraries(result) {
      const container = $('commute-results');
      container.replaceChildren();
      if (result.limitations?.length) {
        result.limitations.forEach((msg) => container.append(text('p', msg, 'directions-warning')));
      }
      if (!result.itineraries?.length) {
        container.append(text('p', 'No feasible itineraries matched your request.', 'empty'));
        return;
      }
      if (result.serviceDate) container.append(text('p', `Travel date ${result.serviceDate} · Pacific time`, 'muted'));

      result.itineraries.forEach((it) => {
        const card = text('article', '', 'admin-card');
        card.append(
          text('strong', `#${it.rank} · ${it.scenario}`),
          text(
            'p',
            `${it.departureTime || '--:--'} → ${it.arrivalTime || '--:--'} · ${it.totalDurationMinutes} min total · ${it.transferCount} transfers · ${number.format(it.walkingDistanceMeters / 1000)} km walk`,
            'route-count',
          ),
        );
        if (it.warnings?.length) {
          it.warnings.forEach((w) => card.append(text('p', w, 'muted')));
        }

        const totalMins = Math.max(1, it.legs.reduce((sum, leg) => sum + (Number(leg.durationMinutes) || 0), 0));
        const gantt = text('div', '', 'commute-gantt');
        gantt.setAttribute('aria-hidden', 'true');
        it.legs.forEach((leg) => {
          const mins = Math.max(1, Number(leg.durationMinutes) || 0);
          const cls = leg.mode === 'SHUTTLE' ? 'leg-shuttle' : leg.mode === 'BART' ? 'leg-bart' : leg.mode === 'BUS' ? 'leg-bus' : '';
          const seg = text('span', `${leg.mode} ${mins}m`, `commute-gantt-leg ${cls}`.trim());
          seg.style.flex = `${Math.max(1, mins)} 1 ${Math.max(54, Math.round((mins / totalMins) * 260))}px`;
          gantt.append(seg);
        });
        card.append(gantt);
        const legsList = text('ol', '', 'stops');
        it.legs.forEach((leg) => {
          const provider = {
            bart_api: 'BART timetable',
            google_transit_schedule: 'Google transit timetable',
            shuttle_schedule: leg.isScheduled ? 'Company shuttle timetable' : 'Estimated shuttle stop time',
            google_routes: 'Google route estimate',
            bart_estimated: 'Estimated BART times',
            distance_estimate: 'Distance-based estimate',
          }[leg.source] || (leg.timeKind === 'scheduled' ? 'Scheduled' : 'Estimated');
          const clock = (instant, fallback) => (
            instant && instant.slice(0, 10) !== result.serviceDate ? `${instant.slice(0, 10)} ${fallback}` : fallback || '--'
          );
          const item = text(
            'li',
            `${leg.mode}: ${leg.origin.name} → ${leg.destination.name} (${clock(leg.departureAt, leg.departureTime)}–${clock(leg.arrivalAt, leg.arrivalTime)}, ${leg.durationMinutes} min, ${provider})`,
          );
          if (leg.availableSeats !== null && leg.availableSeats !== undefined) {
            item.append(text('span', ` · ${leg.availableSeats} seats open`, 'muted'));
          }
          if (leg.instructions?.length) {
            const details = document.createElement('details');
            details.append(text('summary', 'Directions and transfers'));
            const steps = text('ol', '');
            leg.instructions.forEach((instruction) => steps.append(text('li', instruction)));
            details.append(steps);
            item.append(details);
          }
          legsList.append(item);
        });
        card.append(legsList);

        const mapBtn = text('button', 'Preview stops on network map', 'button secondary compact');
        mapBtn.type = 'button';
        mapBtn.addEventListener('click', async () => {
          const points = it.legs.flatMap((leg) => [leg.origin, leg.destination])
            .filter((point) => Number.isFinite(point?.lat) && Number.isFinite(point?.lng))
            .map(({ lat, lng }) => ({ lat, lng }));
          if (points.length < 2) return;
          if (!await ctx.initMap()) {
            mapBtn.textContent = 'Map unavailable — stop details are listed above';
            return;
          }
          mapState.itineraryPath = points;
          ctx.renderMap();
          ctx.fitPoints(points);
          $('map-status').textContent = 'Commute preview connects stops only; it does not show the traveled route.';
          window.ShuttleScopeTabs?.reveal($('map-heading'));
          $('map-heading').scrollIntoView({ behavior: 'auto', block: 'start' });
          $('map-heading').focus({ preventScroll: true });
        });
        card.append(mapBtn);
        container.append(card);
      });
    }

    request('/api/employee/profile').then(renderEmployeeState).catch((err) => {
      $('home-address-status').textContent = err.message;
    });

    // --- The rider's own shuttle: where it is and when it reaches their stop ---
    const SHUTTLE_STATUS = { live: ['Live', 'on'], stale: ['No recent GPS', 'warn'],
      not_reporting: ['Not reporting yet', 'off'], out_of_service: ['Out of service', 'off'] };
    const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles' });

    function renderMyShuttle(data) {
      const box = $('my-shuttle-live');
      if (!box) return;
      box.replaceChildren();
      if (!data.assigned) {
        box.append(text('p', 'No shuttle assigned yet.', 'muted'));
        return;
      }
      const [label, tone] = SHUTTLE_STATUS[data.status] || SHUTTLE_STATUS.not_reporting;
      const head = text('div', '', 'my-shuttle-head');
      const title = text('div', '');
      title.append(text('h3', data.route.shuttle), text('p', data.route.name, 'muted'));
      head.append(title, text('span', label, `status status-${tone}`));
      box.append(head);

      const pickup = data.pickup || {};
      let headline = pickup.name ? `Picks you up at ${pickup.name}${pickup.scheduled ? ' · ' + time(pickup.scheduled) : ''}` : 'Pickup stop not set';
      if (pickup.status === 'arrived') headline = `At ${pickup.name} now`;
      else if (pickup.status === 'passed') headline = `Already passed ${pickup.name} on this trip`;
      else if (pickup.status === 'live' && pickup.arrivalAt) {
        const minutes = Math.max(0, Math.round((new Date(pickup.arrivalAt) - Date.now()) / 60000));
        headline = `Arrives at ${pickup.name} in ${minutes} min · ${clock.format(new Date(pickup.arrivalAt))}`;
      }
      box.append(text('p', headline, 'my-shuttle-eta'));

      const reached = data.stops.filter((stop) => stop.state === 'reached').pop();
      const next = data.stops.find((stop) => stop.state === 'next');
      let where = 'No GPS position yet';
      if (data.trip.reportedAt) {
        const age = Math.max(0, Math.round((Date.now() - new Date(data.trip.reportedAt)) / 1000));
        const place = reached && next ? `Between ${reached.name} and ${next.name}` : reached ? `Past ${reached.name}` : 'On its way';
        where = `${place} · updated ${age < 60 ? age + 's' : Math.round(age / 60) + ' min'} ago`;
      }
      box.append(text('p', where, 'my-shuttle-where'));

      const stops = text('ol', '', 'report-timeline');
      data.stops.forEach((stop) => {
        const item = text('li', '', `stop-${stop.state}${stop.yours ? ' stop-yours' : ''}`);
        const when = [stop.arrival && `Arrives ${time(stop.arrival)}`, stop.departure && `Departs ${time(stop.departure)}`].filter(Boolean).join(' · ');
        item.append(text('span', stop.name + (stop.yours ? ' · your stop' : ''), 'cell-primary'), text('span', when, 'cell-secondary'));
        stops.append(item);
      });
      box.append(stops);

      const yours = data.stops.find((stop) => stop.yours);
      if (data.trip.position && yours) {
        const show = text('button', 'Show on map', 'button secondary compact');
        show.type = 'button';
        show.addEventListener('click', () => {
          window.ShuttleScopeTabs?.reveal($('workspace'));
          ctx.selectHub(String(yours.hubId));
          const hub = ctx.state.hubs.find((item) => item.id === String(yours.hubId));
          if (hub) ctx.fitPoints([data.trip.position, hub.position]);
        });
        box.append(show);
      }
    }

    const loadMyShuttle = () => request('/api/employee/my-shuttle').then(renderMyShuttle).catch(() => {});
    loadMyShuttle();
    setInterval(() => { if (!document.hidden) loadMyShuttle(); }, 10000);

    $('home-address-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      $('home-address-status').textContent = 'Saving home address…';
      try {
        const updated = await request('/api/employee/home-address', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
          body: JSON.stringify({
            address: $('home-address-input').value,
            latitude: $('home-lat-input').value || null,
            longitude: $('home-lng-input').value || null,
          }),
        });
        renderEmployeeState(updated);
        $('home-address-status').textContent = updated.warning || 'Home address saved.';
      } catch (err) {
        $('home-address-status').textContent = err.message;
      }
    });

    // Submit self-service name, email, or password changes for the signed-in user.
    if ($('profile-account-form')) {
      $('profile-account-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        const status = $('profile-account-status');
        status.textContent = 'Saving account details…';
        const payload = {
          name: $('profile-name-input').value,
          email: $('profile-email-input').value,
        };
        const newPassword = $('profile-new-password').value;
        if (newPassword) {
          payload.currentPassword = $('profile-current-password').value;
          payload.newPassword = newPassword;
        }
        try {
          const updated = await request('/api/employee/profile', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify(payload),
          });
          renderEmployeeState(updated);
          $('profile-current-password').value = '';
          $('profile-new-password').value = '';
          const headerName = document.querySelector('.account-name');
          if (headerName && updated.user?.name) headerName.textContent = updated.user.name;
          status.textContent = 'Account details updated.';
        } catch (err) {
          status.textContent = err.message;
        }
      });
    }

    $('commute-plan-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const modes = [...document.querySelectorAll('input[name="commuteMode"]:checked')].map((el) => el.value);
      $('commute-plan-status').textContent = 'Planning multimodal routes…';
      try {
        const result = await request('/api/commute/plan', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
          body: JSON.stringify({
            timeMode: $('commute-time-mode').value,
            targetTime: $('commute-target-time').value,
            serviceDate: $('commute-service-date').value || undefined,
            preference: $('commute-preference').value,
            modes,
          }),
        }, 30000);
        renderItineraries(result);
        $('commute-plan-status').textContent = `${result.itineraries.length} feasible option(s) found.`;
      } catch (err) {
        $('commute-results').replaceChildren();
        $('commute-plan-status').textContent = err.message;
      }
    });
  }

  ctx.initCommutePlanner = initCommutePlanner;
})();
