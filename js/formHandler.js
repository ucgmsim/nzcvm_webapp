// The form: which fields belong to the chosen purpose, the request that the form
// stands for, and what the server says that request's model will be.

// The answer of api/settings: start values, limits and versions.
let siteSettings = null;
// The last answer of api/preview, or null while a request is refused or under way.
window.lastPreview = null;
// The outline of the model that the engine will make, as a Leaflet polygon.
window.modelFootprint = null;

// The page asks for a preview this long after the last change, so that typing a
// number or dragging the box does not ask at every step.
const PREVIEW_DELAY_MS = window.NZCVM_PREVIEW_DELAY_MS ?? 400;
let previewTimer = null;
// Counts the previews asked for, to tell a late answer from the current one.
let previewNumber = 0;

const FORM_BUTTONS = ['generateBtn', 'downloadBtn', 'copyBtn'];

function currentPurpose() {
    return document.querySelector('input[name="purpose"]:checked').value;
}

// Function to show the rows of the chosen purpose and hide the others
function applyPurpose() {
    const purpose = currentPurpose();
    document.querySelectorAll('[data-purposes]').forEach(row => {
        row.classList.toggle('hidden', !row.dataset.purposes.split(' ').includes(purpose));
    });
    // Profiles have sites, not a box.
    document.getElementById('map-container').classList.toggle('profiles-mode', purpose === 'profiles');
    schedulePreview(0);
}

// Function to build the request that the form stands for
function collectRequest() {
    const purpose = currentPurpose();
    const request = { purpose };
    document.querySelectorAll('#rectangle-form [data-key]').forEach(field => {
        if (field.closest('.hidden')) {
            return;
        }
        request[field.dataset.key] = field.type === 'checkbox' ? field.checked
            : field.type === 'number' ? parseFloat(field.value)
                : field.value;
    });
    if (purpose === 'sw4') {
        request.doubling_depths_km = [
            parseFloat(document.getElementById('doubling-1-km').value),
            parseFloat(document.getElementById('doubling-2-km').value)
        ];
    }
    if (purpose === 'profiles') {
        request.sites = window.uploadedSites || [];
    }
    request.format = purpose === 'general'
        ? document.querySelector('input[name="format"]:checked').value
        : siteSettings.start[purpose].format;
    return request;
}

function showFieldError(key, message) {
    document.querySelectorAll('.field-error').forEach(place => {
        place.textContent = place.dataset.for === key && !place.closest('.hidden') ? message : '';
    });
}

function setFormButtons(enabled) {
    FORM_BUTTONS.forEach(id => {
        // While a model is generated, another click must not start a second one:
        // the site generates two at a time for everybody.
        const busy = id === 'generateBtn' && window.runUnderWay;
        document.getElementById(id).disabled = !enabled || busy;
    });
}

// Function to show a message about the form in the status line. A message about a
// run that is under way is left alone.
function showFormStatus(message) {
    const statusMessage = document.getElementById('status-message');
    if (statusMessage.dataset.about === 'run') {
        return;
    }
    statusMessage.textContent = message;
    statusMessage.className = message ? 'status-red' : '';
    statusMessage.dataset.about = 'form';
}

function formatPoints(points) {
    return points >= 1e6 ? `${(points / 1e6).toFixed(1)} million` : points.toLocaleString('en-NZ');
}

function formatSize(bytes) {
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

function formatTime(seconds) {
    return seconds < 120 ? `${seconds} s` : `${Math.round(seconds / 60)} min`;
}

// Function to show what the model will be, or dashes if that is not known
function showPreview(preview) {
    const texts = preview ? {
        'grid-dims-display': preview.grids.length === 1
            ? `${preview.grids[0].nx} x ${preview.grids[0].ny} x ${preview.grids[0].nz}`
            : preview.grids.map(grid => `${grid.name}: ${grid.nx} x ${grid.ny} x ${grid.nz}`).join('; '),
        'grid-total-display': formatPoints(preview.points),
        'grid-modelsize-display': formatSize(preview.bytes),
        'grid-runtime-display': formatTime(preview.seconds)
    } : {};
    ['grid-dims-display', 'grid-total-display', 'grid-modelsize-display', 'grid-runtime-display'].forEach(id => {
        document.querySelector(`#${id} span`).textContent = texts[id] ?? '---';
    });
    drawFootprint(preview ? preview.footprint : null);
}

// Function to draw the model's outline as the engine reports it. The server gives a
// closed ring of [longitude, latitude].
function drawFootprint(ring) {
    if (window.modelFootprint) {
        map.removeLayer(window.modelFootprint);
        window.modelFootprint = null;
    }
    if (!ring) {
        return;
    }
    const corners = ring.slice(0, -1).map(([longitude, latitude]) => [latitude, longitude]);
    window.modelFootprint = L.polygon(corners, {
        className: 'model-footprint',
        color: '#ff7800',
        weight: 2,
        fill: false,
        // So that the rectangle under it can still be dragged.
        interactive: false
    }).addTo(map);
}

// Function to ask for a preview a little later, unless another change comes first
function schedulePreview(delay = PREVIEW_DELAY_MS) {
    if (!siteSettings) {
        return; // The form is not filled in yet
    }
    clearTimeout(previewTimer);
    // What is shown no longer belongs to the form.
    previewNumber++;
    window.lastPreview = null;
    setFormButtons(false);
    previewTimer = setTimeout(requestPreview, delay);
}

// Function to ask the server what the form's model will be
async function requestPreview() {
    const number = previewNumber;
    const request = collectRequest();
    if (request.purpose === 'profiles') {
        // The server would say the same, but a request with far too many sites is
        // larger than it reads at all.
        const most = siteSettings.limits.sites;
        const count = request.sites.length;
        const problem = count === 0 ? 'Upload a file of sites first.'
            : count > most ? `There are ${count.toLocaleString('en-NZ')} sites. The most is ${most.toLocaleString('en-NZ')}.`
                : null;
        if (problem) {
            showPreview(null);
            showFormStatus('');
            showFieldError('sites', problem);
            return;
        }
    }
    let response, answer;
    try {
        response = await fetch('api/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(request),
            signal: AbortSignal.timeout(30000)
        });
        answer = await response.json();
    } catch (error) {
        console.warn('Could not ask for a preview:', error);
        answer = null;
    }
    if (number !== previewNumber) {
        return; // The form has changed since this was asked
    }
    if (response && response.ok) {
        window.lastPreview = answer;
        window.lastPreviewRequest = request;
        showFieldError(null, '');
        showFormStatus('');
        showPreview(answer);
        setFormButtons(true);
    } else if (response && response.status === 400 && answer) {
        showPreview(null);
        showFieldError(answer.field, answer.error);
        showFormStatus(answer.field ? '' : answer.error);
    } else if (response && response.status === 413) {
        showPreview(null);
        showFieldError(null, '');
        showFormStatus('This request is too large for the server.');
    } else {
        showPreview(null);
        showFieldError(null, '');
        showFormStatus('The server could not be reached. Change a value to try again.');
    }
}

// Function to update form with current rectangle bounds (called during/after map interaction)
function updateFormValues() {
    if (!rectangle) return; // Ensure rectangle exists

    const bounds = rectangle.getBounds();
    const center = bounds.getCenter(); // Use center as origin
    const originLat = center.lat;
    const originLon = center.lng;

    const southWest = bounds.getSouthWest();
    const northEast = bounds.getNorthEast();
    const northWest = bounds.getNorthWest();

    const widthMeters = map.distance(southWest, L.latLng(southWest.lat, northEast.lng));
    const heightMeters = map.distance(northWest, southWest);

    const widthKm = widthMeters / 1000;
    const heightKm = heightMeters / 1000;

    document.getElementById('origin-lat').value = originLat.toFixed(6);
    document.getElementById('origin-lon').value = originLon.toFixed(6);

    document.getElementById('extent-x').value = widthKm.toFixed(3);
    document.getElementById('extent-y').value = heightKm.toFixed(3);

    document.getElementById('rotation').value = (window.rotationAngle || 0).toFixed(1);

    schedulePreview();
}

// Function to update the rectangle based on form values
function updateRectangleFromForm() {
    if (!rectangle || !rectangle._path) {
        console.warn("Rectangle not fully initialized yet. Skipping form update.");
        return;
    }

    const originLat = parseFloat(document.getElementById('origin-lat').value);
    const originLon = parseFloat(document.getElementById('origin-lon').value);
    const extentX = parseFloat(document.getElementById('extent-x').value);
    const extentY = parseFloat(document.getElementById('extent-y').value);
    // Read the raw value from the input for rotation
    const newRotationRaw = document.getElementById('rotation').value;
    const newRotation = parseFloat(newRotationRaw); // Parse it

    // Check if parsing was successful and other values are valid
    if (!isNaN(originLat) && !isNaN(originLon) && !isNaN(extentX) && !isNaN(extentY) && extentX > 0 && extentY > 0 && !isNaN(newRotation)) {
        // Calculate new bounds based on form inputs
        const newBounds = calculateBoundsFromOriginAndExtents(originLat, originLon, extentX, extentY);
        rectangle.setBounds(newBounds);

        // Apply rotation, ensuring it's within [0, 360)
        window.rotationAngle = ((newRotation % 360) + 360) % 360;
        applyRotation();
    } else {
        console.warn("Invalid input detected in form. Rectangle not updated.");
    }
}

// Function to fill the form with the server's start values
function fillForm(start) {
    const values = {
        'origin-lat': initialOriginLat.toFixed(6),
        'origin-lon': initialOriginLon.toFixed(6),
        'extent-x': start.extent_x_km.toFixed(3),
        'extent-y': start.extent_y_km.toFixed(3),
        'rotation': start.rotation.toFixed(1),
        'depth-km': start.general.depth_km,
        'spacing-xy-m': start.general.spacing_xy_m,
        'spacing-z-m': start.general.spacing_z_m,
        'spacing-m': start.emod3d.spacing_m,
        'topography': start.emod3d.topography,
        'finest-spacing-m': start.sw4.finest_spacing_m,
        'doubling-1-km': start.sw4.doubling_depths_km[0],
        'doubling-2-km': start.sw4.doubling_depths_km[1],
        'depth-m': start.profiles.depth_m,
        'profile-spacing-z-m': start.profiles.spacing_z_m,
        'min-vs': start.min_vs
    };
    Object.entries(values).forEach(([id, value]) => {
        document.getElementById(id).value = value;
    });
    ['basins', 'taper', 'offshore', 'averaging'].forEach(id => {
        document.getElementById(id).checked = start[id];
    });
    document.getElementById('vs-floor').checked = start.sw4.vs_floor;
    document.querySelector(`input[name="format"][value="${start.general.format}"]`).checked = true;
}

// Fill the form from the server's settings, then ask for the first preview
document.addEventListener('DOMContentLoaded', async function () {
    setFormButtons(false);
    try {
        const response = await fetch('api/settings', { cache: 'no-cache' });
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        siteSettings = await response.json();
    } catch (error) {
        console.error('Could not load the settings:', error);
        showFormStatus('The server could not be reached. Reload the page to try again.');
        return;
    }
    fillForm(siteSettings.start);
    // The outlines may have arrived before the switch for the basins was set.
    showBasins();
    document.getElementById('engine-version').textContent =
        `Engine: nzcvm ${siteSettings.engine}. Data: release ${siteSettings.data} of ucgmsim/nzcvm.`;
    updateRectangleFromForm();
    applyPurpose();
});

// Any change in the form changes the request, and so the preview.
document.getElementById('rectangle-form').addEventListener('input', event => {
    if (event.target.name === 'purpose') {
        applyPurpose();
        return;
    }
    if (['origin-lat', 'origin-lon', 'extent-x', 'extent-y', 'rotation'].includes(event.target.id)) {
        updateRectangleFromForm();
    }
    schedulePreview();
});
