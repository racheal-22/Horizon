(() => {
    const form = document.getElementById("parent-chat-form");
    const input = document.getElementById("parent-chat-question");
    const messages = document.getElementById("parent-chat-messages");
    const status = document.getElementById("parent-chat-status");
    const buttons = form.querySelectorAll("button");
    const suggestions = form.querySelectorAll("[data-question]");
    const history = [];
    let pending = false;

    function addMessage(label, content) {
        const message = document.createElement("div");
        message.className = "bg-light rounded p-2 mb-2 text-break";
        const author = document.createElement("strong");
        author.textContent = label;
        const body = document.createElement("div");
        body.style.whiteSpace = "pre-wrap";
        body.textContent = content;
        message.append(author, body);
        messages.append(message);
        messages.scrollTop = messages.scrollHeight;
        return message;
    }

    async function send(question, clearInput = false) {
        if (pending || !question) return;

        pending = true;
        buttons.forEach(button => { button.disabled = true; });
        if (clearInput) input.value = "";
        status.classList.remove("text-danger");
        status.textContent = "Preparing an answer…";
        const outgoing = addMessage("You", question);

        try {
            const response = await fetch(form.action, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": form.elements.csrfmiddlewaretoken.value,
                },
                body: JSON.stringify({ question, history: history.slice(-4) }),
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || typeof result.reply !== "string") {
                status.textContent = result.error || "The assistant is unavailable. Please try again.";
            } else {
                addMessage("Assistant", result.reply);
                history.push({ question, reply: result.reply.slice(0, 5000) });
                status.textContent = "";
            }
        } catch {
            status.textContent = "Could not reach the assistant. Please try again.";
        } finally {
            if (status.textContent) {
                status.classList.add("text-danger");
                outgoing.remove();
                if (!input.value) input.value = question;
            }
            pending = false;
            buttons.forEach(button => { button.disabled = false; });
        }
    }

    form.addEventListener("submit", event => {
        event.preventDefault();
        send(input.value.trim(), true);
    });

    suggestions.forEach(button => {
        button.addEventListener("click", () => send(button.dataset.question));
    });
})();
