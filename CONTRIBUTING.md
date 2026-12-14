# Contributing to HubRelay

Start with a reproducible transfer. Small, public fixtures are easier to debug than a whole model. Include the OS, Python and HubRelay versions, the selected mode, and the distinction between a metadata check and a verified local file. Remove secrets, local paths, peer addresses and signed URLs before posting logs.

## Local checks

Use a clean Python 3.12 environment, then run the following from the repository root.

```sh
python -m pip install . ruff==0.17.7
ruff check *.py
node --check hubrelay_web/app.js
python -m unittest -v
HUBRELAY_TEST_NETWORK=1 python -m unittest -v test_network test_wan
```

The first suite uses local HTTP and HTTPS fixtures. The additional tests need loopback UDP, TCP and mDNS. Keep test keys and credentials temporary. Do not use a real account in CI.

## Where changes belong

- The CLI entry points are in `launch.py`. File selection, verification and the download flow live in `hubrelay.py`.
- For mirrors, look at `relay_mirrors.py` and `relay_station.py`. Tests should cover bad ranges, truncated responses, retries and credentials.
- Direct transfer, TLS, local discovery and the experimental WAN overlay live in `relay_net.py`, `relay_tls.py`, `relay_discovery.py` and `relay_wan.py`.
- The local API and browser client live in `relay_core.py` and `hubrelay_web/`. Preserve the distinction between source and verification in every result.
- Release verification and witness signatures use separate keys and formats.

Keep optional network features opt-in. For a new transport, please include a test proving a corrupt file never reaches the final output directory. Contributions are provided under [Apache-2.0](LICENSE).
