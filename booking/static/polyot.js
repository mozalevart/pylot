document.querySelectorAll("[data-seats]").forEach(form => {
    const label = form.querySelector("[data-selection]");
    if (!label) return;
    const update = () => {
        const seats = [...form.querySelectorAll("input:checked")].map(input => input.value);
        label.textContent = seats.length ? "Выбрано: " + seats.join(", ") : "Выберите кресла.";
        form.querySelector("button").disabled = seats.length === 0;
    };
    form.addEventListener("change", update);
    update();
});
document.querySelectorAll("[data-deadline]").forEach(label => {
    const tick = () => {
        const seconds = Math.max(0, Math.ceil(Number(label.dataset.deadline) - Date.now() / 1000));
        label.textContent = seconds ? Math.floor(seconds/60) + ":" + String(seconds%60).padStart(2,"0") : "0:00 · срок истёк";
    };
    tick();
    setInterval(tick, 1000);
});
document.querySelectorAll("[data-confirm]").forEach(form => {
    form.addEventListener("submit", event => {
        if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
});
