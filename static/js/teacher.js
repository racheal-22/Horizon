document.addEventListener("change", (event) => {
    const form = event.target.form;
    if (form?.matches("[data-teacher-filters]")) {
        const card = event.target.closest(".teacher-insight-card[id]");
        if (card) {
            form.action = "#" + card.id;
        }
        form.requestSubmit();
    }
});
