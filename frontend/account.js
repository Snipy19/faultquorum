const profileStatus = document.getElementById("profile-status");
const usernameInput = document.getElementById("username");

async function api(path, options) {
    const response = await fetch(path, { cache: "no-store", ...options });
    const data = await response.json();
    if (!response.ok) {
        const message = typeof data.detail === "string" ? data.detail : "Check the form and try again.";
        const error = new Error(message);
        error.status = response.status;
        throw error;
    }
    return data;
}

function showSignedOut() {
    profileStatus.hidden = true;
    document.getElementById("sign-in").hidden = false;
    document.getElementById("account-settings").hidden = true;
    document.getElementById("feedback-guest").hidden = false;
    document.getElementById("feedback-form").hidden = true;
}

async function loadProfile() {
    try {
        const profile = await api("/account");
        usernameInput.value = profile.username;
        localStorage.setItem("username", profile.username);
        document.getElementById("email").textContent = profile.email || "No email on file";
        document.getElementById("sign-in-method").textContent = profile.google_sign_in ? "Google linked" : "Username and password";
        profileStatus.hidden = true;
        document.getElementById("account-settings").hidden = false;
        document.getElementById("feedback-guest").hidden = true;
        document.getElementById("feedback-form").hidden = false;
    } catch (error) {
        if (error.status === 401) showSignedOut();
        else profileStatus.textContent = "Account details could not be loaded. Refresh to try again.";
    }
}

function handleForm(formId, statusId, path, onSuccess) {
    const form = document.getElementById(formId);
    const status = document.getElementById(statusId);
    const button = form.querySelector("button");
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (button.disabled) return;
        button.disabled = true;
        status.textContent = "";
        delete status.dataset.error;
        try {
            const data = await api(path, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(Object.fromEntries(new FormData(form))),
            });
            status.textContent = onSuccess(data, form);
        } catch (error) {
            if (error.status === 401) showSignedOut();
            status.dataset.error = "";
            status.textContent = error.message;
        } finally {
            button.disabled = false;
        }
    });
}

handleForm("username-form", "username-status", "/account/username", data => {
    usernameInput.value = data.username;
    localStorage.setItem("username", data.username);
    return "Username saved.";
});
handleForm("feedback-form", "feedback-status", "/account/feedback", (_data, form) => {
    form.reset();
    return "Feedback saved. Thank you.";
});

loadProfile();
const analysisLimit = document.getElementById("analysis-limit");
api("/pricing").then(data => {
    const limit = data.analysis_requests_per_hour;
    analysisLimit.textContent = `Up to ${limit} analysis requests per account per hour on this deployment.`;
}).catch(() => {
    analysisLimit.textContent = "Analysis limit is temporarily unavailable.";
});
