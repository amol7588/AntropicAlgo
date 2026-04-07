export const environment = {
    production: true,
    // In production, the Angular app is served by nginx on the same origin.
    // All API calls use relative paths so nginx can proxy /api/* and /ws/* to gunicorn.
    // Set to '' (empty string) so service calls like `${apiUrl}/api/...` work as relative URLs.
    apiUrl: ''
};
