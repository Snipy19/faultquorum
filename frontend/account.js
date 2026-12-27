const profileStatus = document.getElementById("profile-status");
const usernameInput = document.getElementById("username");
const passwordVerifyForm = document.getElementById("password-verify-form");
const passwordChangeForm = document.getElementById("password-change-form");
const passwordCodeButton = document.getElementById("password-code-button");
const passwordInput = document.getElementById("new-password");
const confirmPassword = document.getElementById("confirm-password");
const showPasswords = document.getElementById("show-passwords");
const passwordChecks = document.querySelectorAll("#password-checks li");
let verifiedPasswordCode = "";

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
    document.getElementById("security-guest").hidden = false;
    document.getElementById("security-settings").hidden = true;
    document.getElementById("current-plan").hidden = true;
    document.getElementById("plan-usage").hidden = true;
    resetPasswordForms();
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
        document.getElementById("security-guest").hidden = true;
        document.getElementById("security-settings").hidden = false;
        document.getElementById("current-plan").hidden = false;
        loadAnalysisUsage();
        passwordCodeButton.disabled = !profile.email;
        if (!profile.email) {
            document.getElementById("password-help").textContent = "A recovery email is required to change your password.";
        }
    } catch (error) {
        if (error.status === 401) showSignedOut();
        else profileStatus.textContent = "Account details could not be loaded. Refresh to try again.";
    }
}

function handleForm(formId, statusId, path, onSuccess, prepareBody = fields => fields) {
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
            const body = prepareBody(Object.fromEntries(new FormData(form)));
            const data = await api(path, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            status.textContent = onSuccess(data, form, body);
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
    resetPasswordForms();
    document.getElementById("password-status").textContent = "";
    return "Username saved.";
});
handleForm("feedback-form", "feedback-status", "/account/feedback", (_data, form) => {
    form.reset();
    return "Feedback saved. Thank you.";
});

function updatePasswordChecks() {
    const password = passwordInput.value;
    const checks = [password.length >= 8 && password.length <= 128, /[A-Z]/.test(password),
        /[a-z]/.test(password), /[0-9]/.test(password), /[^A-Za-z0-9\s]/.test(password)];
    passwordChecks.forEach((item, index) => item.toggleAttribute("data-met", checks[index]));
    document.getElementById("password-meter").value = checks.filter(Boolean).length;
    passwordInput.setCustomValidity(password && !checks.every(Boolean) ? "Meet all five password requirements." : "");
    confirmPassword.setCustomValidity(confirmPassword.value && password !== confirmPassword.value ? "Passwords do not match." : "");
}

function updatePasswordVisibility() {
    const type = showPasswords.checked ? "text" : "password";
    passwordInput.type = type;
    confirmPassword.type = type;
}

function resetPasswordForms() {
    verifiedPasswordCode = "";
    passwordVerifyForm.reset();
    passwordChangeForm.reset();
    passwordVerifyForm.hidden = true;
    passwordChangeForm.hidden = true;
    passwordCodeButton.textContent = "Send verification code";
    updatePasswordChecks();
    updatePasswordVisibility();
}

passwordInput.addEventListener("input", updatePasswordChecks);
confirmPassword.addEventListener("input", updatePasswordChecks);
showPasswords.addEventListener("change", updatePasswordVisibility);

handleForm("password-code-form", "password-status", "/account/password/code", () => {
    resetPasswordForms();
    passwordCodeButton.textContent = "Resend verification code";
    passwordVerifyForm.hidden = false;
    document.getElementById("password-otp").focus();
    return "Verification code sent to your account email.";
});
handleForm("password-verify-form", "password-status", "/account/password/verify", (_data, form, body) => {
    verifiedPasswordCode = body.otp;
    form.reset();
    form.hidden = true;
    passwordChangeForm.hidden = false;
    passwordInput.focus();
    return "Code verified. Choose your new password.";
});
handleForm("password-change-form", "password-status", "/account/password", () => {
    resetPasswordForms();
    passwordCodeButton.focus();
    return "Password updated.";
}, fields => ({ ...fields, otp: verifiedPasswordCode }));

const sectionLinks = Array.from(document.querySelectorAll("main nav a"));
function showSection() {
    const selected = sectionLinks.find(link => link.hash === location.hash) || sectionLinks[0];
    for (const link of sectionLinks) {
        document.getElementById(link.hash.slice(1)).hidden = link !== selected;
        if (link === selected) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    }
    document.getElementById("section-title").textContent = selected.textContent;
    document.title = selected.textContent + " | FaultQuorum";
    window.scrollTo(0, 0);
}
window.addEventListener("hashchange", showSection);
showSection();
loadProfile();
const analysisLimit = document.getElementById("analysis-limit");
api("/pricing").then(data => {
    analysisLimit.textContent = `${data.free_analyses_per_day} analyses per account per day`;
}).catch(() => {
    analysisLimit.textContent = "Analysis limit is temporarily unavailable.";
});

async function loadAnalysisUsage() {
    const usagePanel = document.getElementById("plan-usage");
    const summary = document.getElementById("analyses-used");
    const reset = document.getElementById("analyses-reset");
    try {
        const usage = await api("/account/analysis-usage");
        summary.textContent = `${usage.used} of ${usage.limit} used today · ${usage.remaining} left`;
        reset.textContent = `Resets at ${new Date(usage.resets_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} local time.`;
        usagePanel.hidden = false;
    } catch (error) {
        if (error.status === 401) showSignedOut();
        else {
            summary.textContent = "Daily usage is temporarily unavailable.";
            usagePanel.hidden = false;
        }
    }
}
