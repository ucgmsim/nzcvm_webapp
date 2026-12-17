// Functions to handle API requests and file downloads

// Global variable to hold the timer interval ID
let countdownIntervalId = null;

function getSelectedModelVersion() {
    const dropdown = document.getElementById('model-version');
    if (!dropdown || dropdown.selectedIndex < 0) {
        return null;
    }

    const selectedOption = dropdown.options[dropdown.selectedIndex];
    const versionFromDataset = selectedOption?.dataset?.modelVersion;
    if (versionFromDataset) {
        return versionFromDataset;
    }

    const versionFromValue = selectedOption?.value;
    if (versionFromValue) {
        const match = versionFromValue.match(/(\d+)p(\d+)(_[^.]*)?_basins\.geojson(?:\.gz)?$/);
        if (match) {
            const descriptor = match[3] || '';
            return `${match[1]}.${match[2]}${descriptor}`;
        }
    }

    const versionText = selectedOption?.textContent?.trim();

    return versionText || null;
}

// Function to collect all configuration data from the form for config file download
function getConfigurationDataForFile() {
    const modelVersion = getSelectedModelVersion();

    return {
        'CALL_TYPE': 'GENERATE_VELOCITY_MOD',
        ...(modelVersion ? { 'MODEL_VERSION': modelVersion } : {}),
        'ORIGIN_LAT': parseFloat(document.getElementById('origin-lat').value),
        'ORIGIN_LON': parseFloat(document.getElementById('origin-lon').value),
        'EXTENT_X': parseFloat(document.getElementById('extent-x').value),
        'EXTENT_Y': parseFloat(document.getElementById('extent-y').value),
        'EXTENT_ZMAX': parseFloat(document.getElementById('extent-zmax').value),
        'EXTENT_ZMIN': parseFloat(document.getElementById('extent-zmin').value),
        'ORIGIN_ROT': parseFloat(document.getElementById('rotation').value),
        'EXTENT_Z_SPACING': parseFloat(document.getElementById('z-spacing').value),
        'EXTENT_LATLON_SPACING': parseFloat(document.getElementById('xy-spacing').value),
        'MIN_VS': parseFloat(document.getElementById('min-vs').value),
        'TOPO_TYPE': document.getElementById('topo-type').value,
        'OUTPUT_DIR': document.getElementById('output-dir').value  // Use form value for config file download
    };
}

// Function to download the configuration file
function downloadConfigFile() {
    const configData = getConfigurationDataForFile();

    // Create configuration file content string
    const config = Object.entries(configData)
        .map(([key, value]) => `${key}=${value}`)
        .join('\n');

    // Create a blob and trigger download
    const blob = new Blob([config], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'nzcvm_config.txt'; // Filename for the download
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

// Function to copy the configuration file content to clipboard
async function copyConfigToClipboard() {
    try {
        const configData = getConfigurationDataForFile();

        // Create configuration file content string
        const config = Object.entries(configData)
            .map(([key, value]) => `${key}=${value}`)
            .join('\n');

        // Use the modern Clipboard API
        await navigator.clipboard.writeText(config);

        // Show temporary success feedback
        const copyBtn = document.getElementById('copyBtn');
        const originalText = copyBtn.textContent;
        copyBtn.textContent = 'Copied!';
        copyBtn.style.backgroundColor = '#28a745';

        // Reset button text and color after 2 seconds
        setTimeout(() => {
            copyBtn.textContent = originalText;
            copyBtn.style.backgroundColor = '';
        }, 2000);

    } catch (err) {
        console.error('Failed to copy to clipboard:', err);

        // Fallback: Show alert with the content
        const configData = getConfigurationDataForFile();
        const config = Object.entries(configData)
            .map(([key, value]) => `${key}=${value}`)
            .join('\n');

        // Show temporary error feedback
        const copyBtn = document.getElementById('copyBtn');
        const originalText = copyBtn.textContent;
        copyBtn.textContent = 'Copy failed - check console';
        copyBtn.style.backgroundColor = '#dc3545';

        // Reset button text and color after 3 seconds
        setTimeout(() => {
            copyBtn.textContent = originalText;
            copyBtn.style.backgroundColor = '';
        }, 3000);

        // As a fallback, show the config in an alert for manual copy
        alert('Failed to copy automatically. Here is the configuration:\n\n' + config);
    }
}

// A proxy between the page and the server ends a request that is not answered
// within about two minutes, and a model can take much longer. So the server only
// starts a run when asked, and the page checks on it until the model is ready.
const CHECK_INTERVAL_MS = window.NZCVM_CHECK_INTERVAL_MS ?? 5000;
// The page stops waiting when this many checks in a row, over at least this long,
// were not answered. The number matters in a hidden tab, where browsers slow the
// checks to about one a minute.
const GIVE_UP_CHECKS = 5;
// A longer gap than this between two checks means that the computer was asleep.
const ASLEEP_MS = 180000;
const GIVE_UP_MS = window.NZCVM_GIVE_UP_MS ?? 60000;

// Function to check on a run once. Returns its state, or null if the check was not
// answered, for example because the network was away for a moment.
async function checkRun(runId) {
    let response;
    try {
        response = await fetch(`run-nzcvm/${runId}`, {
            cache: 'no-store',
            signal: AbortSignal.timeout(30000)
        });
        if (response.ok) {
            return (await response.json()).state;
        }
    } catch (error) {
        console.warn('Could not check on the model:', error);
        return null;
    }
    if (response.status === 404) {
        throw new Error('The server was restarted before your model was finished. Please generate it again.');
    }
    console.warn(`Could not check on the model: HTTP ${response.status}`);
    return null;
}

// Function to wait until a run is done. Calls onState with each state before that.
async function waitForRun(runId, onState) {
    let unanswered = 0;
    let unansweredSince = null;
    let lastCheck = Date.now();
    while (true) {
        if (Date.now() - lastCheck > ASLEEP_MS) {
            unanswered = 0; // Give the network time to come back
        }
        lastCheck = Date.now();
        const state = await checkRun(runId);
        if (state === 'done') {
            return;
        }
        if (state === 'failed') {
            throw new Error('This model could not be generated. Please check its parameters, or try a smaller model.');
        }
        if (state !== null) {
            unanswered = 0;
            onState(state);
        } else {
            unanswered++;
            if (unanswered === 1) {
                unansweredSince = Date.now();
            }
            if (unanswered >= GIVE_UP_CHECKS && Date.now() - unansweredSince > GIVE_UP_MS) {
                throw new Error('The page has lost contact with the server. Please check your connection and generate the model again.');
            }
        }
        await new Promise(resolve => setTimeout(resolve, CHECK_INTERVAL_MS));
    }
}

// Function to trigger the backend model generation and download results
async function generateModelAndDownload() {
    // Clear any existing timer interval
    if (countdownIntervalId) {
        clearInterval(countdownIntervalId);
        countdownIntervalId = null;
    }

    const statusMessage = document.getElementById('status-message');
    statusMessage.className = 'status-orange'; // Set initial color

    // --- Calculate estimated runtime ---
    let estimatedSeconds = 0;
    try {
        // Read values needed for calculation (ensure they exist and are valid)
        const extentX = parseFloat(document.getElementById('extent-x').value);
        const extentY = parseFloat(document.getElementById('extent-y').value);
        const extentLatlonSpacing = parseFloat(document.getElementById('xy-spacing').value); // Renamed from extentLatLonSpacing for consistency
        const extentZmax = parseFloat(document.getElementById('extent-zmax').value);
        const extentZmin = parseFloat(document.getElementById('extent-zmin').value);
        const extentZSpacing = parseFloat(document.getElementById('z-spacing').value);
        const originLat = parseFloat(document.getElementById('origin-lat').value);

        // Check if calculateGridPoints and calculateApproxRunTime are available
        if (typeof calculateGridPoints === 'function' && typeof calculateApproxRunTime === 'function') {
            const gridData = calculateGridPoints(extentX, extentY, extentLatlonSpacing, extentZmax, extentZmin, extentZSpacing, originLat);
            estimatedSeconds = calculateApproxRunTime(gridData.totalGridPoints);
        } else {
            console.warn("Calculation functions not found. Skipping timer estimation.");
            estimatedSeconds = 0; // Default or skip timer
        }
    } catch (calcError) {
        console.error("Error calculating runtime:", calcError);
        estimatedSeconds = 0; // Default or skip timer on calculation error
    }

    // --- Check if estimated runtime exceeds the limit ---
    if (estimatedSeconds >= 3600) {
        statusMessage.innerHTML = 'This website can only generate models that require less than 1 hour. Please reduce the number of points in your grid until the run time is less than 1 hour, or <a href="#" id="download-config-link-for-large-model">download the configuration file</a> and generate the model on your computer.';
        statusMessage.className = 'status-red';
        // Add event listener for the new download link
        const downloadLink = document.getElementById('download-config-link-for-large-model');
        if (downloadLink) {
            downloadLink.addEventListener('click', (e) => {
                e.preventDefault(); // Prevent default link behavior
                downloadConfigFile(); // Call the existing download function
            });
        }
        return; // Stop further execution
    }

    const estimatedTotal = Math.max(0, Math.round(estimatedSeconds)); // Ensure non-negative integer
    let expectedEnd = null; // Set when the server starts generating the model

    // --- Timer Update Function ---
    const updateTimerDisplay = () => {
        // From the clock, because browsers slow the timers of a hidden tab
        const remainingSeconds = Math.round((expectedEnd - Date.now()) / 1000);
        if (remainingSeconds >= 0) {
            const minutes = Math.floor(remainingSeconds / 60);
            const seconds = remainingSeconds % 60;
            statusMessage.textContent = `Generating model. Estimated time remaining: ${minutes}:${seconds.toString().padStart(2, '0')}`;
            statusMessage.className = 'status-chocolate';
        } else {
            // Timer has run out
            statusMessage.textContent = 'Generation taking longer than expected. Please wait.';
            statusMessage.className = 'status-chocolate';
            if (countdownIntervalId) {
                clearInterval(countdownIntervalId); // Stop the interval
                countdownIntervalId = null;
            }
        }
    };

    // --- Start Timer ---
    const startTimer = () => {
        if (estimatedTotal > 0) {
            expectedEnd = Date.now() + estimatedTotal * 1000;
            updateTimerDisplay(); // Initial display
            countdownIntervalId = setInterval(updateTimerDisplay, 1000);
        } else {
            // If estimate is 0 or calculation failed, show generic message
            statusMessage.textContent = 'Generating model... Please wait.';
        }
    };
    const stopTimer = () => {
        if (countdownIntervalId) {
            clearInterval(countdownIntervalId);
            countdownIntervalId = null;
        }
    };
    statusMessage.textContent = 'Sending your request...';

    // Collect form data for the API request
    const modelVersion = getSelectedModelVersion();

    const formData = {
        CALL_TYPE: 'GENERATE_VELOCITY_MOD',
        ...(modelVersion ? { MODEL_VERSION: modelVersion } : {}),
        ORIGIN_LAT: parseFloat(document.getElementById('origin-lat').value),
        ORIGIN_LON: parseFloat(document.getElementById('origin-lon').value),
        ORIGIN_ROT: parseFloat(document.getElementById('rotation').value),
        EXTENT_X: parseFloat(document.getElementById('extent-x').value),
        EXTENT_Y: parseFloat(document.getElementById('extent-y').value),
        EXTENT_ZMAX: parseFloat(document.getElementById('extent-zmax').value),
        EXTENT_ZMIN: parseFloat(document.getElementById('extent-zmin').value),
        EXTENT_Z_SPACING: parseFloat(document.getElementById('z-spacing').value),
        EXTENT_LATLON_SPACING: parseFloat(document.getElementById('xy-spacing').value),
        MIN_VS: parseFloat(document.getElementById('min-vs').value),
        TOPO_TYPE: document.getElementById('topo-type').value
    };


    try {
        const response = await fetch('run-nzcvm/start', { // Relative path since we're served from /nzcvm_webapp/
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(formData),
        });
        if (!response.ok) {
            // Try to get error message from response body
            const errorText = await response.text();
            throw new Error(`Network response was not ok: ${response.statusText}. Server message: ${errorText || 'No details'}`);
        }
        const runId = (await response.json()).id;

        let lastState = null;
        await waitForRun(runId, state => {
            if (state === lastState) {
                return;
            }
            lastState = state;
            if (state === 'queued') {
                statusMessage.textContent = 'Waiting for other models to finish. Yours will be generated after them.';
                statusMessage.className = 'status-chocolate';
            } else {
                startTimer();
            }
        });
        stopTimer();

        // The browser saves the file as it arrives, so that a large model need not
        // fit in the page's memory. The server names the file.
        const link = document.createElement('a');
        link.className = 'hidden-download-link';
        link.href = `run-nzcvm/${runId}/download`;
        link.download = '';
        document.body.appendChild(link);
        link.click();
        link.remove();
        statusMessage.innerHTML = `Model generated successfully, and its download has started. If it has not, <a href="${link.href}" download>download the model here</a>. <a href="https://github.com/ucgmsim/velocity_modelling/blob/main/wiki/OutputFormats.md#hdf5-file-structure" target="_blank" rel="noopener noreferrer">Click here</a> for information about the output format.`;
        statusMessage.className = 'status-green';
    } catch (error) {
        stopTimer();
        console.error('Error generating model:', error);
        statusMessage.textContent = `Error: ${error.message}`; // Display detailed error
        statusMessage.className = 'status-red';
    }
}


// Add click event to copy config button
document.getElementById('copyBtn').addEventListener('click', copyConfigToClipboard);

// Add click event to download config button
document.getElementById('downloadBtn').addEventListener('click', downloadConfigFile);

// Add click event to generate model button
document.getElementById('generateBtn').addEventListener('click', generateModelAndDownload);