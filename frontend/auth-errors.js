function formatAuthError(detail, fallback) {
    if (typeof detail === "string" && detail.trim()) return detail;
    if (!Array.isArray(detail)) return fallback;

    for (const issue of detail) {
        const field = Array.isArray(issue?.loc) ? issue.loc.at(-1) : null;
        if (field !== "password" && field !== "new_password") continue;

        const minimum = issue.ctx?.min_length;
        const maximum = issue.ctx?.max_length;
        if (issue.type === "string_too_short" && Number.isInteger(minimum)) {
            return minimum === 1 ? "Enter your password." : `Password must be at least ${minimum} characters.`;
        }
        if (issue.type === "string_too_long" && Number.isInteger(maximum)) {
            return `Password must be at most ${maximum} characters.`;
        }
        return "Check your password and try again.";
    }
    return fallback;
}
