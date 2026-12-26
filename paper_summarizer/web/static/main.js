function showError(message) {
    const errorDiv = document.getElementById('error-message');
    errorDiv.textContent = message;
    errorDiv.classList.remove('hidden');
}

function setLoading(isLoading) {
    document.getElementById('loading-spinner').classList.toggle('hidden', !isLoading);
    document.querySelector('#summarize-form button[type="submit"]').disabled = isLoading;
}

function showSource(source) {
    document.querySelectorAll('.tab-button').forEach(button => {
        button.classList.toggle('active', button.dataset.source === source);
    });
    const isHistory = source === 'history';
    document.getElementById('summarize-form').classList.toggle('hidden', isHistory);
    document.getElementById('history-list').classList.toggle('hidden', !isHistory);
    if (isHistory) {
        loadHistory();
        return;
    }
    // Only the chosen pane's field is required and sent.
    document.querySelectorAll('[data-pane]').forEach(pane => {
        const active = pane.dataset.pane === source;
        pane.classList.toggle('hidden', !active);
        pane.querySelector('input, textarea').disabled = !active;
    });
}

async function handleSubmit(event) {
    event.preventDefault();
    const formData = new FormData(event.target);
    formData.set('source_type', document.querySelector('.tab-button.active').dataset.source);
    const result = document.getElementById('result');

    document.getElementById('error-message').classList.add('hidden');
    result.classList.add('hidden');
    setLoading(true);
    try {
        const response = await authFetch('/summarize', { method: 'POST', body: formData });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || 'Failed to generate summary');
        }
        document.getElementById('summary').textContent = data.summary;
        result.dataset.entryId = data.summary_id;
        result.classList.remove('hidden');
        loadEvidence();
    } catch (error) {
        showError(error.message);
    } finally {
        setLoading(false);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('summarize-form');
    form.addEventListener('submit', handleSubmit);
    applySavedDefaults(form);

    document.querySelectorAll('.tab-button').forEach(button => {
        button.addEventListener('click', () => showSource(button.dataset.source));
    });
    document.getElementById('generateEvidenceButton').addEventListener('click', generateEvidence);
    document.getElementById('addEvidenceButton').addEventListener('click', addEvidence);
    document.querySelectorAll('[data-action="export-summary"]').forEach(button => {
        button.addEventListener('click', () => exportSummary(button.dataset.format));
    });
    document.getElementById('evidence-list').addEventListener('click', event => {
        const button = event.target.closest('button[data-action]');
        if (!button) {
            return;
        }
        const actions = {
            edit: startEditEvidence,
            delete: deleteEvidence,
            save: saveEvidence,
            cancel: cancelEditEvidence,
        };
        actions[button.dataset.action](button.dataset.id);
    });
});

// Export functionality
async function exportSummary(format = 'txt') {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    if (!entryId) {
        showError('No summary to export');
        return;
    }

    try {
        const response = await authFetch(`/export/${entryId}?format=${format}`);
        if (!response.ok) {
            throw new Error('Failed to export summary');
        }
        
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        if (format === 'md') {
            a.download = `summary_${entryId}.md`;
        } else if (format === 'pdf') {
            a.download = `summary_${entryId}.pdf`;
        } else {
            a.download = `summary_${entryId}.txt`;
        }
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
    } catch (error) {
        showError(error.message);
    }
}

async function loadEvidence() {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    const evidenceList = document.getElementById('evidence-list');
    if (!entryId || !evidenceList) {
        return;
    }

    const response = await authFetch(`/api/summaries/${entryId}/evidence`);
    if (!response.ok) {
        evidenceList.textContent = '';
        const failP = document.createElement('p');
        failP.className = 'text-gray-500';
        failP.textContent = 'Failed to load evidence.';
        evidenceList.appendChild(failP);
        return;
    }
    const data = await response.json();
    if (!data.items || data.items.length === 0) {
        evidenceList.textContent = '';
        const emptyP = document.createElement('p');
        emptyP.className = 'text-gray-500';
        emptyP.textContent = 'No evidence items yet.';
        evidenceList.appendChild(emptyP);
        return;
    }
    evidenceList.textContent = '';
    data.items.forEach(item => {
        const card = document.createElement('div');
        card.className = 'summary-card';

        const flexOuter = document.createElement('div');
        flexOuter.className = 'flex justify-between items-start gap-3';

        const contentDiv = document.createElement('div');
        contentDiv.className = 'flex-1';

        const claimH4 = document.createElement('h4');
        claimH4.className = 'font-semibold mb-2';
        claimH4.textContent = item.claim;
        contentDiv.appendChild(claimH4);

        const evidenceP = document.createElement('p');
        evidenceP.textContent = item.evidence;
        contentDiv.appendChild(evidenceP);

        if (item.location) {
            const locationP = document.createElement('p');
            locationP.className = 'text-xs text-gray-500 mt-2';
            locationP.textContent = item.location;
            contentDiv.appendChild(locationP);
        }

        flexOuter.appendChild(contentDiv);

        const actionDiv = document.createElement('div');
        actionDiv.className = 'flex gap-2';

        const editBtn = document.createElement('button');
        editBtn.className = 'text-xs text-gray-400 hover:text-gray-200';
        editBtn.dataset.action = 'edit';
        editBtn.dataset.id = item.id;
        editBtn.textContent = 'Edit';
        actionDiv.appendChild(editBtn);

        const deleteBtn = document.createElement('button');
        deleteBtn.className = 'text-xs text-red-400 hover:text-red-300';
        deleteBtn.dataset.action = 'delete';
        deleteBtn.dataset.id = item.id;
        deleteBtn.textContent = 'Delete';
        actionDiv.appendChild(deleteBtn);

        flexOuter.appendChild(actionDiv);
        card.appendChild(flexOuter);

        const editDiv = document.createElement('div');
        editDiv.id = 'evidence-edit-' + item.id;
        editDiv.className = 'hidden mt-3 space-y-2';

        const claimInput = document.createElement('input');
        claimInput.className = 'form-input';
        claimInput.id = 'claim-' + item.id;
        claimInput.value = item.claim;
        editDiv.appendChild(claimInput);

        const evidenceInput = document.createElement('input');
        evidenceInput.className = 'form-input';
        evidenceInput.id = 'evidence-' + item.id;
        evidenceInput.value = item.evidence;
        editDiv.appendChild(evidenceInput);

        const locationInput = document.createElement('input');
        locationInput.className = 'form-input';
        locationInput.id = 'location-' + item.id;
        locationInput.value = item.location || '';
        editDiv.appendChild(locationInput);

        const editActionDiv = document.createElement('div');
        editActionDiv.className = 'flex gap-2';

        const saveBtn = document.createElement('button');
        saveBtn.className = 'submit-button';
        saveBtn.dataset.action = 'save';
        saveBtn.dataset.id = item.id;
        saveBtn.textContent = 'Save';
        editActionDiv.appendChild(saveBtn);

        const cancelBtn = document.createElement('button');
        cancelBtn.className = 'submit-button';
        cancelBtn.dataset.action = 'cancel';
        cancelBtn.dataset.id = item.id;
        cancelBtn.textContent = 'Cancel';
        editActionDiv.appendChild(cancelBtn);

        editDiv.appendChild(editActionDiv);
        card.appendChild(editDiv);

        evidenceList.appendChild(card);
    });
}

async function generateEvidence() {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    if (!entryId) {
        showError('Generate a summary first.');
        return;
    }
    const response = await authFetch(`/api/summaries/${entryId}/evidence/generate`, {
        method: 'POST'
    });
    if (!response.ok) {
        showError('Failed to generate evidence.');
        return;
    }
    loadEvidence();
}

async function addEvidence() {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    if (!entryId) {
        showError('Generate a summary first.');
        return;
    }
    const claim = document.getElementById('evidence-claim').value.trim();
    const evidence = document.getElementById('evidence-evidence').value.trim();
    const location = document.getElementById('evidence-location').value.trim();
    if (!claim || !evidence) {
        showError('Claim and evidence are required.');
        return;
    }

    const response = await authFetch(`/api/summaries/${entryId}/evidence`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ claim, evidence, location: location || null })
    });
    if (!response.ok) {
        showError('Failed to add evidence.');
        return;
    }
    document.getElementById('evidence-claim').value = '';
    document.getElementById('evidence-evidence').value = '';
    document.getElementById('evidence-location').value = '';
    loadEvidence();
}

function startEditEvidence(id) {
    const edit = document.getElementById(`evidence-edit-${id}`);
    if (edit) {
        edit.classList.remove('hidden');
    }
}

function cancelEditEvidence(id) {
    const edit = document.getElementById(`evidence-edit-${id}`);
    if (edit) {
        edit.classList.add('hidden');
    }
}

async function saveEvidence(id) {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    const claim = document.getElementById(`claim-${id}`).value.trim();
    const evidence = document.getElementById(`evidence-${id}`).value.trim();
    const location = document.getElementById(`location-${id}`).value.trim();
    if (!claim || !evidence) {
        showError('Claim and evidence are required.');
        return;
    }

    const response = await authFetch(`/api/summaries/${entryId}/evidence/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ claim, evidence, location: location || null })
    });
    if (!response.ok) {
        showError('Failed to update evidence.');
        return;
    }
    loadEvidence();
}

async function deleteEvidence(id) {
    const result = document.getElementById('result');
    const entryId = result.dataset.entryId;
    const response = await authFetch(`/api/summaries/${entryId}/evidence/${id}`, {
        method: 'DELETE'
    });
    if (!response.ok) {
        showError('Failed to delete evidence.');
        return;
    }
    loadEvidence();
}

// History loading
async function loadHistory() {
    const historyList = document.getElementById('history-list');
    if (!historyList) {
        return;
    }
    try {
        const response = await authFetch('/api/summaries');
        const data = await response.json();
        historyList.textContent = '';

        if (!data.items || data.items.length === 0) {
            const noSummP = document.createElement('p');
            noSummP.className = 'text-gray-500';
            noSummP.textContent = 'No summaries yet.';
            historyList.appendChild(noSummP);
            return;
        }

        data.items.slice(0, 5).forEach(summary => {
            const card = document.createElement('div');
            card.className = 'summary-card';

            const h3 = document.createElement('h3');
            h3.className = 'font-semibold mb-2';
            h3.textContent = summary.title || 'Untitled Summary';
            card.appendChild(h3);

            const p = document.createElement('p');
            p.textContent = summary.summary;
            card.appendChild(p);

            historyList.appendChild(card);
        });
    } catch (error) {
        historyList.textContent = '';
        const histFailP = document.createElement('p');
        histFailP.className = 'text-gray-500';
        histFailP.textContent = 'Failed to load history.';
        historyList.appendChild(histFailP);
    }
}
