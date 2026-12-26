async function loadStorage() {
    try {
        const response = await authFetch('/api/storage');
        if (!response.ok) {
            return;
        }
        const storage = await response.json();
        const bar = document.getElementById('storageUsageBar');
        const text = document.getElementById('storageUsageText');
        if (bar) {
            bar.style.width = `${storage.usedPercent}%`;
        }
        if (text) {
            const usedMb = (storage.usedBytes / (1024 * 1024)).toFixed(2);
            const maxMb = (storage.maxBytes / (1024 * 1024)).toFixed(0);
            text.textContent = `${usedMb}MB used of ${maxMb}MB (${storage.summaryCount} summaries)`;
        }
    } catch (error) {
        console.error('Failed to load storage usage:', error);
    }
}

async function loadSettings() {
    try {
        const response = await authFetch('/api/settings');
        const settings = await response.json();

        document.getElementById('defaultModel').value = settings.defaultModel;
        document.getElementById('summaryLength').value = settings.summaryLength;
        document.getElementById('summaryLengthValue').textContent = `${settings.summaryLength} sentences`;
        document.querySelector(`input[name="citations"][value="${settings.citationHandling}"]`).checked = true;
    } catch (error) {
        console.error('Failed to load settings:', error);
    }
}

function setupSlider() {
    const slider = document.getElementById('summaryLength');
    const value = document.getElementById('summaryLengthValue');

    slider.addEventListener('input', function() {
        value.textContent = `${this.value} sentences`;
    });
}

async function saveSettings() {
    const settings = {
        defaultModel: document.getElementById('defaultModel').value,
        summaryLength: parseInt(document.getElementById('summaryLength').value, 10),
        citationHandling: document.querySelector('input[name="citations"]:checked').value,
        autoSave: true
    };

    try {
        const response = await authFetch('/api/settings', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(settings)
        });

        if (response.ok) {
            alert('Settings saved successfully');
        } else {
            throw new Error('Failed to save settings');
        }
    } catch (error) {
        console.error('Failed to save settings:', error);
        alert('Failed to save settings. Please try again.');
    }
}

function confirmClearData() {
    if (confirm('Are you sure you want to clear all saved summaries? This action cannot be undone.')) {
        clearData();
    }
}

async function clearData() {
    try {
        const response = await authFetch('/api/clear-data', {
            method: 'POST'
        });

        if (response.ok) {
            alert('All data cleared successfully');
            await loadStorage();
        } else {
            throw new Error('Failed to clear data');
        }
    } catch (error) {
        console.error('Failed to clear data:', error);
        alert('Failed to clear data. Please try again.');
    }
}

document.addEventListener('DOMContentLoaded', () => {
    // The saved model can only be selected once the list is filled.
    fillModels(document.getElementById('defaultModel')).then(loadSettings);
    loadStorage();
    setupSlider();

    const clearButton = document.getElementById('clearDataButton');
    const saveButton = document.getElementById('saveSettingsButton');

    if (clearButton) {
        clearButton.addEventListener('click', confirmClearData);
    }
    if (saveButton) {
        saveButton.addEventListener('click', saveSettings);
    }
});
