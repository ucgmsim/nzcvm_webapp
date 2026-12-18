// The basins' outlines on the map. The server makes them from the engine's meshes.

let basinsLayer = null;
let legend = null;

function addLegend() {
    if (legend) {
        return;
    }
    legend = L.control({ position: 'bottomright' });
    legend.onAdd = function () {
        const div = L.DomUtil.create('div', 'legend');
        div.innerHTML = '<h4>Basin Regions</h4>' +
            '<i class="legend-basin-icon"></i> Basin Areas<br>';
        return div;
    };
    legend.addTo(map);
}

// Function to show the outlines while the model has basins, and hide them otherwise
function showBasins() {
    const wanted = document.getElementById('basins').checked;
    if (!basinsLayer) {
        return; // Not loaded yet
    }
    if (wanted && !map.hasLayer(basinsLayer)) {
        basinsLayer.addTo(map);
        addLegend();
        // The rectangle must stay on top, so that it can be dragged.
        if (window.rectangle) {
            rectangle.bringToFront();
        }
    } else if (!wanted && map.hasLayer(basinsLayer)) {
        map.removeLayer(basinsLayer);
        if (legend) {
            map.removeControl(legend);
            legend = null;
        }
    }
}

// Function to load the outlines once
async function loadBasins() {
    let data;
    try {
        const response = await fetch('api/outlines', { signal: AbortSignal.timeout(60000) });
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        data = await response.json();
    } catch (error) {
        // The page works without them.
        console.error('Could not load the basin outlines:', error);
        return;
    }
    basinsLayer = L.geoJSON(data, {
        style: function () {
            return {
                color: "#ba0045",
                weight: 1,
                fillOpacity: 0.3
            };
        },
        onEachFeature: function (feature, layer) {
            if (feature.properties && feature.properties.name) {
                layer.bindPopup('Basin: ' + feature.properties.name);
            }
        }
    });
    showBasins();
}

document.getElementById('basins').addEventListener('change', showBasins);
document.addEventListener('DOMContentLoaded', loadBasins);
