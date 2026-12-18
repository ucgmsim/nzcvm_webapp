// Functions to handle API requests and file downloads

// Global variable to hold the timer interval ID
let countdownIntervalId = null;

// The configuration of the form's model, as the server wrote it. It is what the
// engine will run, with paths that work in a folder which holds a release's data.
function currentConfig() {
    return window.lastPreview ? window.lastPreview.config : null;
}

// Function to download the configuration file
function downloadConfigFile() {
    const config = currentConfig();
    if (config === null) {
        return;
    }
    const blob = new Blob([config], { type: 'application/toml' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'nzcvm.toml'; // The name that the config has in a model's zip
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

// Function to show a result on the copy button for a moment
function flashCopyButton(text, colour, milliseconds) {
    const copyBtn = document.getElementById('copyBtn');
    const originalText = copyBtn.dataset.text ?? copyBtn.textContent;
    copyBtn.dataset.text = originalText;
    copyBtn.textContent = text;
    copyBtn.style.backgroundColor = colour;
    setTimeout(() => {
        copyBtn.textContent = originalText;
        copyBtn.style.backgroundColor = '';
    }, milliseconds);
}

// Function to copy the configuration file content to clipboard
async function copyConfigToClipboard() {
    const config = currentConfig();
    if (config === null) {
        return;
    }
    try {
        await navigator.clipboard.writeText(config);
        flashCopyButton('Copied!', '#28a745', 2000);
    } catch (err) {
        console.error('Failed to copy to clipboard:', err);
        flashCopyButton('Copy failed - check console', '#dc3545', 3000);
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
        response = await fetch(`api/runs/${runId}`, {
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

// Function to turn the server's answer to a request that it did not start into an
// error. The server answers with a sentence for the user: 400 if the request is
// refused, with the field that the sentence is about; 503 if the site is busy;
// 410 if this page is from an earlier release.
async function startError(response) {
    let answer = null;
    try {
        answer = await response.json();
    } catch (notJson) {
        // A proxy's own error page, for example
    }
    if (!answer || typeof answer.error !== 'string') {
        return new Error(`The server could not start your model (status ${response.status}). Please try again in a few minutes.`);
    }
    if (response.status === 400 && answer.field) {
        showFieldError(answer.field, answer.error);
    }
    const error = new Error(answer.error);
    error.fromServer = true;
    return error;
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

    // The request and the estimate of its run time are those of the last preview,
    // which is what the form shows.
    if (!window.lastPreview) {
        return;
    }
    const formData = window.lastPreviewRequest;
    const estimatedSeconds = window.lastPreview.seconds;
    statusMessage.dataset.about = 'run';
    // Until this run has ended, the button starts no other one.
    window.runUnderWay = true;
    document.getElementById('generateBtn').disabled = true;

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

    try {
        const response = await fetch('api/runs', { // Relative path since we're served from /nzcvm_webapp/
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(formData),
        });
        if (!response.ok) {
            throw await startError(response);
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
        link.href = `api/runs/${runId}/download`;
        link.download = '';
        document.body.appendChild(link);
        link.click();
        link.remove();
        statusMessage.innerHTML = `Model generated successfully, and its download has started. If it has not, <a href="${link.href}" download>download the model here</a>. <a href="https://github.com/ucgmsim/nzcvm#reading-the-output" target="_blank" rel="noopener noreferrer">Click here</a> for information about the output format.`;
        statusMessage.className = 'status-green';
    } catch (error) {
        stopTimer();
        console.error('Error generating model:', error);
        // What the server said about the request is shown as it is.
        statusMessage.textContent = error.fromServer ? error.message : `Error: ${error.message}`;
        statusMessage.className = 'status-red';
    } finally {
        // From now on a message about the form may replace this one.
        statusMessage.dataset.about = 'done';
        window.runUnderWay = false;
        document.getElementById('generateBtn').disabled = !window.lastPreview;
    }
}


// Add click event to copy config button
document.getElementById('copyBtn').addEventListener('click', copyConfigToClipboard);

// Add click event to download config button
document.getElementById('downloadBtn').addEventListener('click', downloadConfigFile);

// Add click event to generate model button
document.getElementById('generateBtn').addEventListener('click', generateModelAndDownload);