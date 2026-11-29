# Postman collection

The same collection is published in the public [TubePull Developer API workspace](https://www.postman.com/tubepull/tubepull-developer-api/overview) on Postman, where you can fork it directly. To use the files here instead, import both into Postman:

- [`TubePull-Developer-API.postman_collection.json`](TubePull-Developer-API.postman_collection.json): the five v1 endpoints (metadata, download, status, credits, key creation), using bearer auth from `{{apiKey}}`.
- [`TubePull.postman_environment.json`](TubePull.postman_environment.json): sets `baseUrl` to `https://tubepull.com/api/v1` and `apiKey` to a placeholder.

Put your real key in the environment's **Current value** only. Postman doesn't sync or share that field, so your key stays out of exported and shared files. Get a key at [tubepull.com/developers](https://tubepull.com/developers).

The collection is built from the [OpenAPI spec](../openapi/openapi.json). Example bodies show placeholder values, not real responses.
