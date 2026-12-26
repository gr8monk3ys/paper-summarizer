// Kept out of the page because the Content-Security-Policy blocks inline scripts.
const target = document.getElementById('swagger-ui');
SwaggerUIBundle({
    url: target.dataset.openapiUrl,
    domNode: target,
    deepLinking: true,
});
