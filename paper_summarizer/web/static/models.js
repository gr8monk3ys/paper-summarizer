// Fill a <select> with the models this server offers. One that cannot run yet is
// listed but disabled, with the reason.
async function fillModels(select) {
    const response = await fetch('/models');
    const groups = await response.json();
    Object.values(groups).flat().forEach(model => {
        const option = document.createElement('option');
        option.value = model.id;
        option.textContent = model.available
            ? model.description
            : `${model.description} (not set up on this server)`;
        option.disabled = !model.available;
        select.appendChild(option);
    });
}

// Start a form from the defaults saved on the settings page.
async function applySavedDefaults(form) {
    const select = form.querySelector('[name="model_type"]');
    await fillModels(select);
    const response = await authFetch('/api/settings');
    if (!response.ok) {
        return;
    }
    const saved = await response.json();
    const option = Array.from(select.options).find(item => item.value === saved.defaultModel);
    if (option && !option.disabled) {
        select.value = saved.defaultModel;
    }
    form.querySelector('[name="num_sentences"]').value = saved.summaryLength;
    form.querySelector('[name="keep_citations"]').checked = saved.citationHandling === 'keep';
}
