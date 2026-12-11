# Local deployment

Copy deploy/.env.example to deploy/.env and set the application origin and pre-provisioned Hugging Face cache path. Supply secrets through the process environment. Run the following from the repository root.

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml up --build -d
docker compose --env-file deploy/.env -f deploy/compose.yaml exec -it api python -m mcp_server.admin_cli setup-password
```

The frontend proxies the single API worker. Application state lives in the app_state volume. The default Compose setup supports manual hosted review with consent. For the webhook reviewer, provision CUDA and mount the local adapter separately or use the native [local setup](../README.md). The build excludes model weights and the archive.
