/* Multi-Operator Flight Monitoring Center — Frontend Controller */

const monState = {
  data: null,
  map: null,
  layerGroup: null,
  charts: {
    operator: null,
    types: null,
    severities: null,
  },
  autoTimer: null,
};

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.remove('show'), 3200);
}

function esc(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function fmtDuration(sec) {
  const total = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function fmtDistance(m) {
  const v = Number(m || 0);
  return v >= 1000 ? `${(v / 1000).toFixed(2)} km` : `${Math.round(v)} m`;
}

function fmtDateTime(iso) {
  if (!iso) return 'N/D';
  try {
    return new Date(iso).toLocaleString('es-AR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

async function fetchLiveKp() {
  try {
    const res = await fetch('/api/kp/current');
    const data = await res.json();
    const pill = document.getElementById('kpLivePill');
    document.getElementById('kpLiveVal').textContent = `${data.kp_index} · ${data.level}`;
    pill.className = `kp-pill ${data.severity || 'ok'}`;
    pill.title = `${data.advisory} (Fuente: ${data.source})`;
  } catch {
    document.getElementById('kpLiveVal').textContent = 'Sin conexión';
  }
}

function getFilterParams() {
  const params = new URLSearchParams();
  const op = document.getElementById('fltOperator').value;
  const ftype = document.getElementById('fltType').value;
  const sev = document.getElementById('fltSeverity').value;
  const st = document.getElementById('fltStatus').value;
  if (op) params.set('pilot_name', op);
  if (ftype) params.set('flight_type', ftype);
  if (sev) params.set('severity', sev);
  if (st) params.set('status', st);
  return params.toString();
}

async function loadMonitoringOverview(silent = false) {
  const qs = getFilterParams();
  const res = await fetch(`/api/monitoring/overview${qs ? `?${qs}` : ''}`);
  if (!res.ok) {
    if (!silent) showToast('Error al cargar datos del centro de monitoreo');
    return;
  }
  const data = await res.json();
  monState.data = data;

  populateOperatorFilter(data.available_operators || []);
  renderKpis(data.kpis);
  renderOperatorLegend(data.operators || []);
  renderConsolidatedMap(data.map_flights || [], data.active_findings || []);
  renderFindingsFeed(data.active_findings || []);
  renderOperatorsTable(data.operators || []);
  renderCharts(data.charts);

  document.getElementById('lastUpdated').textContent =
    `Actualizado: ${new Date().toLocaleTimeString('es-AR')}`;
}

function populateOperatorFilter(names) {
  const sel = document.getElementById('fltOperator');
  const current = sel.value;
  const existing = Array.from(sel.options).map(o => o.value);
  const desired = ['', ...names];
  if (existing.length === desired.length && existing.every((v, i) => v === desired[i])) {
    return;
  }
  sel.innerHTML =
    '<option value="">Todos los operadores</option>' +
    names.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
  sel.value = names.includes(current) ? current : '';
}

function renderKpis(k) {
  document.getElementById('kpiOperators').textContent = k.active_operators;
  document.getElementById('kpiFlights').textContent = k.total_flights;
  document.getElementById('kpiDuration').textContent = `Tiempo total: ${fmtDuration(k.total_duration_seconds)}`;
  document.getElementById('kpiDistance').textContent = fmtDistance(k.total_distance_m);
  document.getElementById('kpiMaxAlt').textContent = `Altura máx: ${(k.max_altitude_m || 0).toFixed(1)} m`;
  document.getElementById('kpiOpenFindings').textContent = k.open_findings;
  document.getElementById('kpiCritFindings').textContent =
    `Críticas / Altas: ${k.critical_findings} · Total: ${k.total_findings}`;

  const fCard = document.getElementById('kpiFindingsCard');
  fCard.classList.toggle('kpi-alert-active', k.critical_findings > 0);

  document.getElementById('kpiBattery').textContent =
    k.avg_battery_end_pct != null ? `${k.avg_battery_end_pct}%` : 'N/D';
  document.getElementById('kpiSats').textContent =
    `Batería fin prom · Satélites: ${k.avg_satellites != null ? k.avg_satellites : 'N/D'}`;
  document.getElementById('kpiImages').textContent = k.total_images;
}

function renderOperatorLegend(operators) {
  const box = document.getElementById('operatorLegend');
  if (!operators.length) {
    box.innerHTML = '';
    return;
  }
  box.innerHTML = operators
    .map(
      op => `
      <button class="legend-chip" onclick="filterByOperator('${esc(op.pilot_name)}')" title="Filtrar por ${esc(op.pilot_name)}">
        <span class="legend-dot" style="background:${op.color};"></span>
        <span>${esc(op.pilot_name)} (${op.flights_count})</span>
      </button>
    `
    )
    .join('');
}

function initMapOnce() {
  if (monState.map) return;
  monState.map = L.map('monitoringMap').setView([-24.7821, -65.4232], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap',
  }).addTo(monState.map);
  monState.layerGroup = L.layerGroup().addTo(monState.map);
}

function renderConsolidatedMap(flights, findings) {
  initMapOnce();
  monState.layerGroup.clearLayers();
  const bounds = [];

  flights.forEach(f => {
    if (f.coords && f.coords.length > 1) {
      L.polyline(f.coords, {
        color: f.color,
        weight: 3.2,
        opacity: 0.88,
      })
        .bindPopup(`
          <strong>#${f.id} ${esc(f.title)}</strong><br>
          Operador: <strong>${esc(f.pilot_name)}</strong><br>
          Tipo: ${esc(f.flight_type).toUpperCase()} · ${fmtDuration(f.duration_seconds)} · ${fmtDistance(f.total_distance_m)}<br>
          Bat: ${f.battery_start_pct ?? '?'}%→${f.battery_end_pct ?? '?'}% · KP: ${f.kp_index ?? 'N/D'}<br>
          <a href="/api/flights/${f.id}/report.pdf" target="_blank">Descargar PDF</a> ·
          <a href="/api/flights/${f.id}/report.html" target="_blank">Ver Informe</a>
        `)
        .addTo(monState.layerGroup);

      const startPt = f.coords[0];
      L.circleMarker(startPt, {
        radius: 5.5,
        color: '#ffffff',
        fillColor: f.color,
        fillOpacity: 1,
        weight: 2,
      })
        .bindTooltip(`${f.pilot_name}: ${f.title}`)
        .addTo(monState.layerGroup);

      f.coords.forEach(c => bounds.push(c));
    } else if (f.takeoff_lat != null && f.takeoff_lon != null) {
      const pt = [f.takeoff_lat, f.takeoff_lon];
      L.circleMarker(pt, {
        radius: 6,
        color: '#ffffff',
        fillColor: f.color,
        fillOpacity: 1,
        weight: 2,
      })
        .bindPopup(`<strong>${esc(f.title)}</strong><br>Operador: ${esc(f.pilot_name)}`)
        .addTo(monState.layerGroup);
      bounds.push(pt);
    }
  });

  findings.forEach(fd => {
    if (fd.lat == null || fd.lon == null) return;
    const fill =
      fd.severity === 'critica'
        ? '#dc2626'
        : fd.severity === 'alta'
          ? '#ea580c'
          : fd.severity === 'media'
            ? '#ca8a04'
            : '#0284c7';
    const thumb =
      fd.images && fd.images.length
        ? `<img src="${fd.images[0].url}" style="width:170px;height:105px;object-fit:cover;border-radius:6px;margin-top:6px;display:block;" />`
        : '';
    L.circleMarker([fd.lat, fd.lon], {
      radius: fd.status === 'resuelta' ? 6 : 8.5,
      color: '#ffffff',
      fillColor: fill,
      fillOpacity: fd.status === 'resuelta' ? 0.55 : 0.95,
      weight: 2,
    })
      .bindPopup(`
        <span style="text-transform:uppercase;font-weight:700;color:${fill};">${esc(fd.severity)}</span> · ${esc(fd.status)}<br>
        <strong>${esc(fd.title)}</strong><br>
        Operador: ${esc(fd.pilot_name)} · Vuelo #${fd.flight_id}<br>
        ${thumb}
      `)
      .addTo(monState.layerGroup);
    bounds.push([fd.lat, fd.lon]);
  });

  if (bounds.length) {
    monState.map.fitBounds(bounds, { padding: [26, 26], maxZoom: 15 });
  }
}

function focusPointOnMap(lat, lon) {
  if (!monState.map || lat == null || lon == null) return;
  monState.map.setView([lat, lon], 16, { animate: true });
  document.getElementById('monitoringMap').scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function renderFindingsFeed(findings) {
  document.getElementById('feedCount').textContent = findings.length;
  const box = document.getElementById('findingsFeed');
  if (!findings.length) {
    box.innerHTML =
      '<div style="color:#64748b; font-size:13px; padding:16px; text-align:center;">Sin novedades para los filtros seleccionados.</div>';
    return;
  }

  box.innerHTML = findings
    .map(fd => {
      const thumbs = (fd.images || [])
        .map(img => `<a href="${img.url}" target="_blank"><img src="${img.url}" alt="${esc(img.filename)}" /></a>`)
        .join('');
      return `
        <div class="finding-card">
          <div class="finding-top">
            <div>
              <span class="sev-badge sev-${esc(fd.severity)}">${esc(fd.severity)}</span>
              <strong style="margin-left:6px; font-size:13.5px;">${esc(fd.title)}</strong>
            </div>
            <select class="status-select" onchange="changeFindingStatus(${fd.id}, this.value)">
              <option value="abierta" ${fd.status === 'abierta' ? 'selected' : ''}>Abierta</option>
              <option value="en_revision" ${fd.status === 'en_revision' ? 'selected' : ''}>En revisión</option>
              <option value="resuelta" ${fd.status === 'resuelta' ? 'selected' : ''}>Resuelta</option>
            </select>
          </div>
          <div style="font-size:12px; color:var(--muted); margin-top:5px;">
            <span class="legend-dot" style="background:${fd.operator_color}; vertical-align:middle;"></span>
            <strong>${esc(fd.pilot_name)}</strong> · Vuelo #${fd.flight_id} (${esc(fd.flight_title)}) · ${esc(fd.category)}
          </div>
          ${fd.description ? `<div style="font-size:12.5px; color:var(--text); margin-top:5px;">${esc(fd.description)}</div>` : ''}
          ${thumbs ? `<div class="thumb-row">${thumbs}</div>` : ''}
          <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;">
            ${
              fd.lat != null && fd.lon != null
                ? `<button class="btn btn-sm" onclick="focusPointOnMap(${fd.lat}, ${fd.lon})">Ubicar en mapa</button>`
                : ''
            }
            <a class="btn btn-sm" href="/api/flights/${fd.flight_id}/report.pdf" target="_blank">PDF</a>
            <button class="btn btn-sm" onclick="resendAlert(${fd.id})">Reenviar alerta</button>
          </div>
        </div>
      `;
    })
    .join('');
}

function renderOperatorsTable(operators) {
  const tbody = document.getElementById('operatorsTableBody');
  if (!operators.length) {
    tbody.innerHTML =
      '<tr><td colspan="10" style="text-align:center; color:#64748b; padding:18px;">No hay operadores registrados todavía.</td></tr>';
    return;
  }

  tbody.innerHTML = operators
    .map(
      op => `
      <tr class="op-row" onclick="filterByOperator('${esc(op.pilot_name)}')">
        <td>
          <span class="legend-dot" style="background:${op.color}; margin-right:6px;"></span>
          <strong>${esc(op.pilot_name)}</strong>
        </td>
        <td class="mono">${op.flights_count}</td>
        <td class="mono">${fmtDuration(op.total_duration_seconds)}</td>
        <td class="mono">${fmtDistance(op.total_distance_m)}</td>
        <td class="mono">${(op.max_altitude_m || 0).toFixed(1)} m</td>
        <td class="mono">${op.avg_battery_consumed_pct != null ? `-${op.avg_battery_consumed_pct}%` : 'N/D'}</td>
        <td class="mono">${op.avg_satellites != null ? op.avg_satellites : 'N/D'}</td>
        <td>
          <span class="tag ${op.findings_open > 0 ? 'tag-alert' : ''}">
            ${op.findings_open} / ${op.findings_total}
          </span>
        </td>
        <td>
          <div style="font-size:12.5px; font-weight:600;">${esc(op.last_flight_title)}</div>
          <div style="font-size:11.5px; color:#64748b;">${fmtDateTime(op.last_flight_time)} · ${esc(op.last_location || 'Sin ubicación')}</div>
        </td>
        <td onclick="event.stopPropagation()">
          <a class="btn btn-sm" href="/api/flights/${op.last_flight_id}/report.pdf" target="_blank">PDF</a>
        </td>
      </tr>
    `
    )
    .join('');
}

function renderCharts(charts) {
  if (!charts) return;

  // 1. By Operator
  if (monState.charts.operator) monState.charts.operator.destroy();
  const opCtx = document.getElementById('chartByOperator');
  monState.charts.operator = new Chart(opCtx, {
    type: 'bar',
    data: {
      labels: charts.by_operator.labels,
      datasets: [
        {
          label: 'Vuelos',
          data: charts.by_operator.flights,
          backgroundColor: charts.by_operator.colors,
          borderRadius: 6,
        },
        {
          label: 'Distancia (km)',
          data: charts.by_operator.distance_km,
          backgroundColor: '#94a3b8',
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: 'bottom' } },
      scales: { y: { beginAtZero: true } },
    },
  });

  // 2. Flight types doughnut
  if (monState.charts.types) monState.charts.types.destroy();
  const tCtx = document.getElementById('chartFlightTypes');
  const ft = charts.by_flight_type;
  monState.charts.types = new Chart(tCtx, {
    type: 'doughnut',
    data: {
      labels: ['Lineal', 'Orbital', 'Grilla', 'Estacionario'],
      datasets: [
        {
          data: [ft.lineal, ft.orbital, ft.grilla, ft.estacionario],
          backgroundColor: ['#0284c7', '#059669', '#d97706', '#64748b'],
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { position: 'bottom' },
        title: { display: true, text: 'Tipos de Vuelo' },
      },
    },
  });

  // 3. Findings severity doughnut
  if (monState.charts.severities) monState.charts.severities.destroy();
  const sCtx = document.getElementById('chartSeverities');
  const sv = charts.by_severity;
  monState.charts.severities = new Chart(sCtx, {
    type: 'doughnut',
    data: {
      labels: ['Crítica', 'Alta', 'Media', 'Baja'],
      datasets: [
        {
          data: [sv.critica, sv.alta, sv.media, sv.baja],
          backgroundColor: ['#dc2626', '#ea580c', '#eab308', '#0284c7'],
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { position: 'bottom' },
        title: { display: true, text: 'Novedades por Severidad' },
      },
    },
  });
}

function filterByOperator(name) {
  const sel = document.getElementById('fltOperator');
  sel.value = sel.value === name ? '' : name;
  loadMonitoringOverview();
}

async function changeFindingStatus(findingId, newStatus) {
  const res = await fetch(`/api/findings/${findingId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status: newStatus }),
  });
  if (res.ok) {
    showToast(`Estado actualizado a ${newStatus.replace('_', ' ')}`);
    await loadMonitoringOverview(true);
  }
}

async function resendAlert(findingId) {
  const res = await fetch(`/api/findings/${findingId}/notify`, { method: 'POST' });
  if (res.ok) showToast('Alerta reenviada por los canales configurados');
}

function setupAutoRefresh() {
  clearInterval(monState.autoTimer);
  if (document.getElementById('chkAutoRefresh').checked) {
    monState.autoTimer = setInterval(() => {
      loadMonitoringOverview(true);
      fetchLiveKp();
    }, 30000);
  }
}

// Event bindings
['fltOperator', 'fltType', 'fltSeverity', 'fltStatus'].forEach(id => {
  document.getElementById(id).addEventListener('change', () => loadMonitoringOverview());
});

document.getElementById('btnClearFilters').addEventListener('click', () => {
  ['fltOperator', 'fltType', 'fltSeverity', 'fltStatus'].forEach(id => {
    document.getElementById(id).value = '';
  });
  loadMonitoringOverview();
});

document.getElementById('btnRefreshNow').addEventListener('click', () => {
  loadMonitoringOverview();
  fetchLiveKp();
  showToast('Centro de monitoreo actualizado');
});

document.getElementById('chkAutoRefresh').addEventListener('change', setupAutoRefresh);

// Initial load
fetchLiveKp();
loadMonitoringOverview();
setupAutoRefresh();
