/* DJI Air 3S & RC 2 Flight Manager — Frontend Controller */

let state = {
  flights: [],
  selectedFlight: null,
  filterType: '',
  map: null,
  chart: null,
};

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.remove('show'), 3400);
}

function fmtDuration(sec) {
  const total = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function fmtDateTime(iso) {
  if (!iso) return 'N/D';
  try {
    return new Date(iso).toLocaleString('es-AR', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return iso;
  }
}

function esc(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function openModal(id) {
  document.getElementById(id).classList.add('open');
}
function closeModal(id) {
  document.getElementById(id).classList.remove('open');
}
function openSyncModal() {
  openModal('syncModal');
  scanDevices();
}
function openImportModal() {
  openModal('importModal');
}

async function fetchLiveKp() {
  try {
    const res = await fetch('/api/kp/current');
    const data = await res.json();
    const pill = document.getElementById('kpLivePill');
    const val = document.getElementById('kpLiveVal');
    val.textContent = `${data.kp_index} · ${data.level}`;
    pill.className = `kp-pill ${data.severity || 'ok'}`;
    pill.title = `${data.advisory} (Fuente: ${data.source})`;
  } catch {
    document.getElementById('kpLiveVal').textContent = 'Sin conexión';
  }
}

async function fetchFlights() {
  const qs = state.filterType ? `?flight_type=${encodeURIComponent(state.filterType)}` : '';
  const res = await fetch(`/api/flights${qs}`);
  const data = await res.json();
  state.flights = data.flights || [];

  document.getElementById('sumFlights').textContent = data.summary.total_flights;
  document.getElementById('sumDuration').textContent = fmtDuration(data.summary.total_duration_seconds);
  document.getElementById('sumDistance').textContent =
    data.summary.total_distance_m >= 1000
      ? `${(data.summary.total_distance_m / 1000).toFixed(2)} km`
      : `${Math.round(data.summary.total_distance_m)} m`;
  document.getElementById('sumFindings').textContent = data.summary.total_findings;

  renderFlightList();

  if (state.flights.length > 0) {
    const stillExists = state.selectedFlight && state.flights.some(f => f.id === state.selectedFlight.id);
    const targetId = stillExists ? state.selectedFlight.id : state.flights[0].id;
    await selectFlight(targetId);
  } else {
    state.selectedFlight = null;
    document.getElementById('emptyState').style.display = 'block';
    document.getElementById('flightDetail').style.display = 'none';
  }
}

function renderFlightList() {
  const container = document.getElementById('flightList');
  if (!state.flights.length) {
    container.innerHTML = `<div style="padding:18px; text-align:center; color:var(--muted); font-size:13px;">No hay vuelos registrados todavía.</div>`;
    return;
  }

  container.innerHTML = state.flights
    .map(f => {
      const active = state.selectedFlight && state.selectedFlight.id === f.id ? 'active' : '';
      const bat =
        f.battery_start_pct != null || f.battery_end_pct != null
          ? `🔋 ${f.battery_start_pct ?? '?'}%→${f.battery_end_pct ?? '?'}%`
          : '';
      const sats = f.satellites_avg != null ? `🛰 ${f.satellites_avg}` : '';
      const kp = f.kp_index != null ? `KP ${f.kp_index}` : '';
      return `
        <div class="flight-item ${active}" onclick="selectFlight(${f.id})">
          <div class="flight-item-top">
            <div class="flight-item-title">${esc(f.title)}</div>
            <span class="tag tag-type">${esc(f.flight_type)}</span>
          </div>
          <div class="flight-item-meta">
            ${fmtDateTime(f.start_time)} · ${fmtDuration(f.duration_seconds)} · ${Math.round(f.total_distance_m)} m
          </div>
          <div class="flight-item-tags">
            ${bat ? `<span class="tag">${bat}</span>` : ''}
            ${sats ? `<span class="tag">${sats}</span>` : ''}
            ${kp ? `<span class="tag">${kp}</span>` : ''}
            ${f.findings_count > 0 ? `<span class="tag tag-alert">⚠ ${f.findings_count} nov.</span>` : ''}
            ${f.images_count > 0 ? `<span class="tag">📷 ${f.images_count}</span>` : ''}
          </div>
        </div>
      `;
    })
    .join('');
}

async function selectFlight(id) {
  const res = await fetch(`/api/flights/${id}`);
  if (!res.ok) return;
  const data = await res.json();
  state.selectedFlight = data.flight;
  renderFlightList();
  renderFlightDetail(data.flight);
}

function renderFlightDetail(f) {
  document.getElementById('emptyState').style.display = 'none';
  const root = document.getElementById('flightDetail');
  root.style.display = 'block';

  const batDelta =
    f.battery_start_pct != null && f.battery_end_pct != null
      ? `Consumo: ${f.battery_start_pct - f.battery_end_pct}%`
      : 'Sin datos de consumo';
  const takeoffCoord =
    f.takeoff_lat != null && f.takeoff_lon != null
      ? `${f.takeoff_lat.toFixed(6)}, ${f.takeoff_lon.toFixed(6)}`
      : 'N/D';
  const landingCoord =
    f.landing_lat != null && f.landing_lon != null
      ? `${f.landing_lat.toFixed(6)}, ${f.landing_lon.toFixed(6)}`
      : 'N/D';

  const parseNotesHtml = (f.parse_notes || []).length
    ? `<div class="notice-box">${f.parse_notes.map(n => `• ${esc(n)}`).join('<br>')}</div>`
    : '';

  root.innerHTML = `
    <div class="detail-header">
      <div>
        <h2>#${f.id} — ${esc(f.title)}</h2>
        <div class="detail-sub">
          <strong>${esc(f.aircraft_model)}</strong> + <strong>${esc(f.rc_model)}</strong> ·
          Piloto: ${esc(f.pilot_name || 'No especificado')} ·
          Ubicación: ${esc(f.location_name || 'No especificada')} ·
          Fuente: <code>${esc(f.source_filename || f.source_format)}</code>
        </div>
      </div>
      <div class="export-bar">
        <a class="btn btn-dark" href="/api/flights/${f.id}/report.pdf" target="_blank">Descargar PDF</a>
        <a class="btn" href="/api/flights/${f.id}/report.html" target="_blank">Informe HTML</a>
        <a class="btn" href="/api/flights/${f.id}/export.geojson" target="_blank">GeoJSON</a>
        <a class="btn" href="/api/flights/${f.id}/export.csv" target="_blank">CSV</a>
        <button class="btn btn-danger" onclick="deleteFlight(${f.id})">Eliminar</button>
      </div>
    </div>

    ${parseNotesHtml}

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Inicio / Fin de Vuelo</div>
        <div class="kpi-value" style="font-size:14px;">${fmtDateTime(f.start_time)}</div>
        <div class="kpi-sub">Fin: ${fmtDateTime(f.end_time)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Tiempo de Vuelo</div>
        <div class="kpi-value">${fmtDuration(f.duration_seconds)}</div>
        <div class="kpi-sub">Tipo: <strong>${esc(f.flight_type).toUpperCase()}</strong></div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Altura Máxima</div>
        <div class="kpi-value">${(f.max_altitude_m || 0).toFixed(1)} m</div>
        <div class="kpi-sub">Promedio: ${(f.avg_altitude_m || 0).toFixed(1)} m</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Distancia Recorrida</div>
        <div class="kpi-value">${(f.total_distance_m || 0).toFixed(0)} m</div>
        <div class="kpi-sub">Máx. al despegue: ${(f.max_distance_from_home_m || 0).toFixed(0)} m</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Velocidad Máxima</div>
        <div class="kpi-value">${((f.max_speed_ms || 0) * 3.6).toFixed(1)} km/h</div>
        <div class="kpi-sub">${(f.max_speed_ms || 0).toFixed(1)} m/s · Prom ${((f.avg_speed_ms || 0) * 3.6).toFixed(1)} km/h</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Batería Inicio → Fin</div>
        <div class="kpi-value">${f.battery_start_pct ?? 'N/D'}% → ${f.battery_end_pct ?? 'N/D'}%</div>
        <div class="kpi-sub">${batDelta}${f.battery_min_voltage_v ? ` · Mín ${f.battery_min_voltage_v}V` : ''}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Satélites GNSS</div>
        <div class="kpi-value">${f.satellites_avg ?? 'N/D'} prom</div>
        <div class="kpi-sub">Mín: ${f.satellites_min ?? 'N/D'} · Máx: ${f.satellites_max ?? 'N/D'}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Índice KP (0–9)</div>
        <div class="kpi-value">KP ${f.kp_index ?? 'N/D'}</div>
        <div class="kpi-sub">${esc(f.kp_level || '')} · ${esc(f.kp_source || '')}</div>
      </div>
      <div class="kpi-card" style="grid-column: span 2;">
        <div class="kpi-label">Coordenadas Geográficas</div>
        <div class="kpi-value" style="font-size:14px;">Despegue: ${takeoffCoord}</div>
        <div class="kpi-sub">Aterrizaje: ${landingCoord}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Tipo de Vuelo (Editable)</div>
        <select id="editFlightType" onchange="updateFlightQuick(${f.id})" style="margin-top:6px; width:100%; padding:6px; border-radius:6px; border:1px solid var(--hairline);">
          <option value="lineal" ${f.flight_type === 'lineal' ? 'selected' : ''}>Lineal</option>
          <option value="orbital" ${f.flight_type === 'orbital' ? 'selected' : ''}>Orbital</option>
          <option value="grilla" ${f.flight_type === 'grilla' ? 'selected' : ''}>Grilla / Mapeo</option>
          <option value="estacionario" ${f.flight_type === 'estacionario' ? 'selected' : ''}>Estacionario</option>
        </select>
      </div>
    </div>

    <div class="two-col">
      <div class="panel" style="margin-bottom:0;">
        <div class="panel-header">
          <h3>Mapa de Trayectoria y Novedades</h3>
          <span style="font-size:12px; color:var(--muted);">Clic en el mapa para cargar coordenadas de una novedad</span>
        </div>
        <div id="flightMap"></div>
      </div>
      <div class="panel" style="margin-bottom:0;">
        <div class="panel-header">
          <h3>Telemetría en el Tiempo</h3>
          <span style="font-size:12px; color:var(--muted);">Altura, velocidad, batería y satélites</span>
        </div>
        <div class="chart-wrap"><canvas id="telemetryChart"></canvas></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Novedades Detectadas (${(f.findings || []).length})</h3>
      </div>

      <form id="findingForm" class="form-grid" style="margin-bottom:18px; padding-bottom:16px; border-bottom:1px solid var(--hairline-soft);">
        <div class="field">
          <label>Título de la novedad</label>
          <input name="title" type="text" required placeholder="Ej: Cerco perimetral dañado / Vegetación sobre línea" />
        </div>
        <div class="field">
          <label>Categoría</label>
          <select name="category">
            <option value="Inspección">Inspección</option>
            <option value="Seguridad">Seguridad</option>
            <option value="Infraestructura">Infraestructura</option>
            <option value="Vegetación">Vegetación</option>
            <option value="Ambiental">Ambiental</option>
            <option value="Técnica">Técnica</option>
          </select>
        </div>
        <div class="field">
          <label>Severidad</label>
          <select name="severity">
            <option value="baja">Baja</option>
            <option value="media" selected>Media</option>
            <option value="alta">Alta</option>
            <option value="critica">Crítica</option>
          </select>
        </div>
        <div class="field">
          <label>Imágenes aéreas de la novedad (Air 3S .JPG/.PNG)</label>
          <input name="images" type="file" accept="image/*" multiple />
        </div>
        <div class="field">
          <label>Latitud (automática de foto o clic en mapa)</label>
          <input id="findingLat" name="lat" type="number" step="0.000001" placeholder="${f.takeoff_lat ?? ''}" />
        </div>
        <div class="field">
          <label>Longitud</label>
          <input id="findingLon" name="lon" type="number" step="0.000001" placeholder="${f.takeoff_lon ?? ''}" />
        </div>
        <div class="field full">
          <label>Descripción detallada</label>
          <textarea name="description" rows="2" placeholder="Detalle del hallazgo, acción requerida..."></textarea>
        </div>
        <div class="field full" style="flex-direction:row; align-items:center; justify-content:space-between; flex-wrap:wrap;">
          <label style="display:flex; align-items:center; gap:8px; cursor:pointer;">
            <input name="notify" type="checkbox" checked />
            Notificar inmediatamente (App + Webhook / Telegram / Email SMTP configurados)
          </label>
          <button type="submit" class="btn btn-primary">Registrar Novedad y Notificar</button>
        </div>
      </form>

      <div id="findingsContainer">
        ${renderFindingsHtml(f.findings || [])}
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Galería de Imágenes Aéreas del Vuelo (${(f.images || []).length})</h3>
        <form id="galleryUploadForm" style="display:flex; gap:8px; align-items:center;">
          <input id="galleryFiles" type="file" accept="image/*" multiple style="font-size:12px;" />
          <button type="submit" class="btn btn-sm btn-primary">Subir fotos Air 3S</button>
        </form>
      </div>
      <div class="gallery-grid">
        ${
          (f.images || []).length
            ? f.images
                .map(
                  img => `
                  <div class="img-card">
                    <a href="${img.url}" target="_blank"><img src="${img.url}" alt="${esc(img.filename)}" /></a>
                    <div class="img-card-body">
                      <strong>${esc(img.filename)}</strong><br />
                      ${img.lat != null ? `GPS: ${img.lat.toFixed(5)}, ${img.lon.toFixed(5)}<br />` : ''}
                      ${img.altitude_m != null ? `Alt. rel: ${img.altitude_m.toFixed(1)} m · ` : ''}
                      ${esc(img.camera_model || 'DJI Air 3S')}
                    </div>
                  </div>
                `
                )
                .join('')
            : '<div style="color:var(--muted); font-size:13px;">Todavía no hay imágenes aéreas adjuntas a este vuelo.</div>'
        }
      </div>
    </div>
  `;

  initFlightMap(f);
  initTelemetryChart(f);

  document.getElementById('findingForm').addEventListener('submit', e => submitFinding(e, f.id));
  document.getElementById('galleryUploadForm').addEventListener('submit', e => uploadGalleryImages(e, f.id));
}

function renderFindingsHtml(findings) {
  if (!findings.length) {
    return '<div style="color:var(--muted); font-size:13px;">No se detectaron novedades en este vuelo.</div>';
  }
  return findings
    .map(fd => {
      const notifBadges = (fd.notifications || [])
        .map(n => `<span class="tag">${esc(n.channel)}: ${esc(n.status)}</span>`)
        .join('');
      const thumbs = (fd.images || [])
        .map(img => `<a href="${img.url}" target="_blank"><img src="${img.url}" alt="${esc(img.filename)}" /></a>`)
        .join('');
      return `
        <div class="finding-card">
          <div class="finding-top">
            <div>
              <span class="sev-badge sev-${esc(fd.severity)}">${esc(fd.severity)}</span>
              <strong style="margin-left:6px;">${esc(fd.title)}</strong>
              <span class="tag" style="margin-left:6px;">${esc(fd.category)}</span>
              ${fd.is_auto_detected ? '<span class="tag">Auto-telemetría</span>' : ''}
            </div>
            <div style="display:flex; gap:6px; align-items:center;">
              <button class="btn btn-sm" onclick="resendNotification(${fd.id})">Reenviar alerta</button>
              <button class="btn btn-sm btn-danger" onclick="deleteFinding(${fd.id})">Borrar</button>
            </div>
          </div>
          ${fd.description ? `<p style="margin:8px 0 4px; font-size:13px; color:#d5d8dd;">${esc(fd.description)}</p>` : ''}
          <div style="font-size:12px; color:var(--muted); margin-top:4px;">
            ${
              fd.lat != null && fd.lon != null
                ? `GPS: ${fd.lat.toFixed(6)}, ${fd.lon.toFixed(6)} · <a href="https://www.google.com/maps?q=${fd.lat},${fd.lon}" target="_blank">Abrir en Google Maps</a>`
                : 'Sin coordenadas'
            }
          </div>
          ${thumbs ? `<div class="thumb-row">${thumbs}</div>` : ''}
          ${notifBadges ? `<div class="flight-item-tags" style="margin-top:8px;">${notifBadges}</div>` : ''}
        </div>
      `;
    })
    .join('');
}

function initFlightMap(f) {
  if (state.map) {
    state.map.remove();
    state.map = null;
  }
  const pts = (f.track || []).filter(p => p.lat && p.lon);
  const center = pts.length
    ? [pts[0].lat, pts[0].lon]
    : f.takeoff_lat != null
      ? [f.takeoff_lat, f.takeoff_lon]
      : [-24.7821, -65.4232];

  const map = L.map('flightMap').setView(center, 15);
  L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
    maxZoom: 19,
    attribution: 'Imágenes &copy; Esri, Maxar, Earthstar Geographics',
  }).addTo(map);
  L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}', {
    maxZoom: 19,
    opacity: 0.8,
  }).addTo(map);

  if (pts.length > 1) {
    const latlngs = pts.map(p => [p.lat, p.lon]);
    L.polyline(latlngs, { color: '#000', weight: 6, opacity: 0.35 }).addTo(map);
    const poly = L.polyline(latlngs, { color: '#34c759', weight: 3 }).addTo(map);
    L.circleMarker(latlngs[0], { radius: 7, color: '#fff', fillColor: '#2c8cff', fillOpacity: 1, weight: 2 })
      .bindPopup('<strong>Despegue</strong>')
      .addTo(map);
    L.circleMarker(latlngs[latlngs.length - 1], { radius: 7, color: '#fff', fillColor: '#ffffff', fillOpacity: 1, weight: 2 })
      .bindPopup('<strong>Aterrizaje</strong>')
      .addTo(map);
    map.fitBounds(poly.getBounds(), { padding: [24, 24] });
  }

  (f.findings || []).forEach((fd, idx) => {
    if (fd.lat != null && fd.lon != null) {
      L.circleMarker([fd.lat, fd.lon], { radius: 8, color: '#fff', fillColor: '#ff453a', fillOpacity: 0.95, weight: 2 })
        .bindPopup(`<strong>#${idx + 1} ${esc(fd.title)}</strong><br>${esc(fd.category)} (${esc(fd.severity)})`)
        .addTo(map);
    }
  });

  (f.images || []).forEach(img => {
    if (img.lat != null && img.lon != null) {
      L.circleMarker([img.lat, img.lon], { radius: 6, color: '#fff', fillColor: '#ffc400', fillOpacity: 0.95, weight: 2 })
        .bindPopup(`<strong>📷 ${esc(img.filename)}</strong><br><img src="${img.url}" style="width:160px;border-radius:6px;margin-top:4px;"/>`)
        .addTo(map);
    }
  });

  map.on('click', e => {
    const latIn = document.getElementById('findingLat');
    const lonIn = document.getElementById('findingLon');
    if (latIn && lonIn) {
      latIn.value = e.latlng.lat.toFixed(6);
      lonIn.value = e.latlng.lng.toFixed(6);
      showToast(`Coordenadas cargadas: ${latIn.value}, ${lonIn.value}`);
    }
  });

  state.map = map;
}

function initTelemetryChart(f) {
  if (state.chart) {
    state.chart.destroy();
    state.chart = null;
  }
  const ctx = document.getElementById('telemetryChart');
  const track = f.track || [];
  if (!ctx || !track.length) return;

  const labels = track.map(p => `${Math.round(p.elapsed_s)}s`);
  state.chart = new Chart(ctx, {
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'Altura (m)', data: track.map(p => p.altitude_m), borderColor: '#2c8cff', borderWidth: 2, tension: 0.25, pointRadius: 0 },
        { label: 'Velocidad (m/s)', data: track.map(p => p.speed_ms), borderColor: '#ffc400', borderWidth: 1.5, tension: 0.25, pointRadius: 0 },
        { label: 'Batería (%)', data: track.map(p => p.battery_pct), borderColor: '#34c759', borderWidth: 1.5, tension: 0.25, pointRadius: 0 },
        { label: 'Satélites', data: track.map(p => p.satellites), borderColor: '#bf8cff', borderWidth: 1.5, tension: 0.25, pointRadius: 0 },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { position: 'bottom', labels: { color: '#9a9ea5', boxWidth: 12, boxHeight: 2, font: { family: 'Barlow', size: 12 } } },
        tooltip: { backgroundColor: '#25272a', titleFont: { family: 'Barlow' }, bodyFont: { family: 'Barlow' } },
      },
      scales: {
        x: { ticks: { color: '#6c7077', maxTicksLimit: 8, font: { family: 'Barlow Semi Condensed' } }, grid: { color: 'rgba(255,255,255,0.05)' } },
        y: { ticks: { color: '#6c7077', font: { family: 'Barlow Semi Condensed' } }, grid: { color: 'rgba(255,255,255,0.05)' } },
      },
    },
  });
}

async function updateFlightQuick(flightId) {
  const flight_type = document.getElementById('editFlightType').value;
  await fetch(`/api/flights/${flightId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ flight_type }),
  });
  showToast(`Tipo de vuelo actualizado a ${flight_type.toUpperCase()}`);
  await fetchFlights();
}

async function deleteFlight(flightId) {
  if (!confirm(`¿Eliminar el vuelo #${flightId} y todas sus novedades?`)) return;
  await fetch(`/api/flights/${flightId}`, { method: 'DELETE' });
  showToast(`Vuelo #${flightId} eliminado`);
  await fetchFlights();
  await fetchNotificationsCount();
}

async function submitFinding(e, flightId) {
  e.preventDefault();
  const fd = new FormData(e.target);
  fd.set('notify', e.target.querySelector('[name="notify"]').checked ? 'true' : 'false');

  const res = await fetch(`/api/flights/${flightId}/findings`, {
    method: 'POST',
    body: fd,
  });
  if (!res.ok) {
    const err = await res.json();
    showToast(err.detail || 'Error al registrar novedad');
    return;
  }
  showToast('Novedad registrada y notificación procesada');
  await selectFlight(flightId);
  await fetchNotificationsCount();
}

async function uploadGalleryImages(e, flightId) {
  e.preventDefault();
  const input = document.getElementById('galleryFiles');
  if (!input.files.length) return;
  const fd = new FormData();
  for (const file of input.files) fd.append('files', file);
  const res = await fetch(`/api/flights/${flightId}/images`, { method: 'POST', body: fd });
  if (res.ok) {
    showToast(`${input.files.length} imagen(es) aérea(s) adjuntada(s)`);
    await selectFlight(flightId);
  }
}

async function resendNotification(findingId) {
  const res = await fetch(`/api/findings/${findingId}/notify`, { method: 'POST' });
  if (res.ok) {
    showToast('Notificación reenviada por los canales configurados');
    if (state.selectedFlight) await selectFlight(state.selectedFlight.id);
    await fetchNotificationsCount();
  }
}

async function deleteFinding(findingId) {
  if (!confirm('¿Eliminar esta novedad?')) return;
  await fetch(`/api/findings/${findingId}`, { method: 'DELETE' });
  showToast('Novedad eliminada');
  if (state.selectedFlight) await selectFlight(state.selectedFlight.id);
  await fetchNotificationsCount();
}

async function scanDevices() {
  const box = document.getElementById('detectedDevicesBox');
  box.innerHTML = '<div style="font-size:13px; color:var(--muted);">Escaneando puertos USB / MTP...</div>';
  const res = await fetch('/api/devices');
  const data = await res.json();
  if (!data.devices.length) {
    box.innerHTML = `<div style="font-size:13px; color:var(--muted); padding:10px; border:1px dashed var(--hairline); border-radius:8px;">
      No se detectó ningún DJI RC 2 ni DJI Air 3S conectado por USB en este momento.
      Conectá el control encendido en modo "Transferencia de archivos" o indicá la carpeta manualmente abajo.
    </div>`;
    return;
  }
  box.innerHTML = data.devices
    .map(
      d => `
      <div class="finding-card" style="display:flex; justify-content:space-between; align-items:center;">
        <div>
          <strong>${esc(d.label)}</strong> · <span class="tag">${esc(d.connection)}</span>
          <div style="font-size:12px; color:var(--muted); margin-top:3px;">
            Logs: ${d.available_logs} · Fotos: ${d.available_images} · ${esc(d.path || d.usb_id || '')}
          </div>
        </div>
        <button class="btn btn-sm btn-primary" onclick="triggerDeviceSync('${esc(d.kind === 'rc2_mtp' ? 'mtp' : 'folder')}', '${esc(d.path || '')}')">
          Sincronizar
        </button>
      </div>
    `
    )
    .join('');
}

async function triggerDeviceSync(mode, sourcePath) {
  showToast('Sincronizando archivos desde el dispositivo...');
  const res = await fetch('/api/devices/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      mode,
      source_path: sourcePath || null,
      pilot_name: document.getElementById('syncPilot').value || null,
      location_name: document.getElementById('syncLocation').value || null,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail || 'Error al sincronizar');
    return;
  }
  showToast(`Sincronizados ${data.imported_flights.length} vuelo(s) y ${data.copied_images} foto(s)`);
  closeModal('syncModal');
  await fetchFlights();
}

async function fetchNotificationsCount() {
  const res = await fetch('/api/notifications?limit=40');
  const data = await res.json();
  const list = data.notifications || [];
  document.getElementById('alertCount').textContent = list.length;
  return list;
}

async function openAlertsModal() {
  openModal('alertsModal');
  const [healthRes, list] = await Promise.all([fetch('/api/health').then(r => r.json()), fetchNotificationsCount()]);
  const ch = healthRes.channels || {};
  document.getElementById('channelsStatus').innerHTML = `
    <strong>Canales activos:</strong>
    App: ✅ ·
    Webhook: ${ch.webhook ? '✅ Configurado' : '⚪ Sin configurar (.env)'} ·
    Telegram: ${ch.telegram ? '✅ Configurado' : '⚪ Sin configurar'} ·
    Email SMTP: ${ch.email_smtp ? '✅ Configurado' : '⚪ Sin configurar'}
  `;
  const box = document.getElementById('alertsList');
  if (!list.length) {
    box.innerHTML = '<div style="color:var(--muted); font-size:13px;">No hay notificaciones registradas todavía.</div>';
    return;
  }
  box.innerHTML = list
    .map(
      n => `
      <div class="finding-card">
        <div class="finding-top">
          <strong>${esc(n.finding_title || 'Alerta')}</strong>
          <span class="tag">${esc(n.channel)} · ${esc(n.status)}</span>
        </div>
        <div style="font-size:12px; color:var(--muted); margin-top:4px;">${esc(n.detail)}</div>
        <div style="font-size:11.5px; color:var(--muted); margin-top:4px;">
          Vuelo #${n.flight_id} (${esc(n.flight_title || '')}) · ${fmtDateTime(n.created_at)}
        </div>
      </div>
    `
    )
    .join('');
}

// Event Listeners
document.getElementById('btnSyncModal').addEventListener('click', openSyncModal);
document.getElementById('btnImportModal').addEventListener('click', openImportModal);
document.getElementById('btnAlertsModal').addEventListener('click', openAlertsModal);

document.getElementById('typeFilters').addEventListener('click', e => {
  const btn = e.target.closest('.chip');
  if (!btn) return;
  document.querySelectorAll('#typeFilters .chip').forEach(c => c.classList.remove('active'));
  btn.classList.add('active');
  state.filterType = btn.dataset.type || '';
  fetchFlights();
});

document.getElementById('manualSyncForm').addEventListener('submit', e => {
  e.preventDefault();
  const path = document.getElementById('syncFolderPath').value.trim();
  if (!path) {
    showToast('Ingresá una ruta de carpeta válida');
    return;
  }
  triggerDeviceSync('folder', path);
});

document.getElementById('importForm').addEventListener('submit', async e => {
  e.preventDefault();
  const btn = document.getElementById('btnImportSubmit');
  btn.disabled = true;
  btn.textContent = 'Procesando...';
  try {
    const fd = new FormData(e.target);
    if (!fd.get('kp_index')) fd.delete('kp_index');
    const res = await fetch('/api/flights/import', { method: 'POST', body: fd });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Error al importar log');
      return;
    }
    showToast(`Vuelo #${data.flight.id} importado (${data.flight.flight_type.toUpperCase()})`);
    e.target.reset();
    closeModal('importModal');
    state.selectedFlight = data.flight;
    await fetchFlights();
    await fetchNotificationsCount();
  } finally {
    btn.disabled = false;
    btn.textContent = 'Procesar e Importar';
  }
});

// Initial load
fetchLiveKp();
fetchFlights();
fetchNotificationsCount();
