![HubRelay — Many sources. One verified file. Official hubs, mirrors and peers feed a single transfer checked against a reference SHA-256 digest.](docs/assets/architecture.svg)

<p align="center">
  <a href="README.zh-CN.md"><b>简体中文</b></a> &nbsp; · &nbsp;
  <a href="#try-it-in-a-minute">Quick start</a> &nbsp; · &nbsp;
  <a href="https://github.com/glin93/HubRelay/releases">Downloads</a> &nbsp; · &nbsp;
  <a href="#turn-a-mirror-into-a-seed">Run a station</a> &nbsp; · &nbsp;
  <a href="API.md">Core API</a> &nbsp; · &nbsp;
  <a href="LICENSE">Apache 2.0</a>
</p>

**Your lab just downloaded a 100 GB model. Why send another 100 GB through the same internet connection?**

HubRelay lets the next machine fetch model weights and datasets from a nearby copy, an HTTPS mirror, or the official hub. Give it a repository ID. It finds available sources, resumes interrupted transfers, and tells you **who supplied the bytes** and **which digest they matched**. No torrent file to create or hunt down.

```sh
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --lan
```

Already run a mirror? **The files on your disks can seed the network.** A single station can serve multiple repositories in place and introduce clients to other peers. Sharing is opt-in.

## Try it in a minute

| Linux CPU | Portable | Headless |
|---|---|---|
| x86_64 · Intel / AMD | [CLI + web UI](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-0.2.0-linux-x86_64.tar.gz) | [Core](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-Core-0.2.0-linux-x86_64.tar.gz) |
| aarch64 · ARM64 | [CLI + web UI](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-0.2.0-linux-aarch64.tar.gz) | [Core](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-Core-0.2.0-linux-aarch64.tar.gz) |

**Linux** · Both builds include Python and the official SDKs. Tested on native Ubuntu 22.04 with glibc 2.35. Run this in a new directory on a supported machine.

```sh
arch=$(uname -m)
base=https://github.com/glin93/HubRelay/releases/download/v0.2.0
pkg=HubRelay-0.2.0-linux-$arch
curl -fLO "$base/$pkg.tar.gz" && curl -fLO "$base/SHA256SUMS-linux" &&
  grep -F "  $pkg.tar.gz" SHA256SUMS-linux | sha256sum -c - &&
  tar -xzf "$pkg.tar.gz" && "./$pkg/hubrelay" --version
```

Run `"./$pkg/hubrelay" ui --open` on a desktop. For a server, extract the Core archive and run `./hubrelay-core core --events` inside its folder. See [Linux setup and SSH access](docs/LINUX.md).

**Apple Silicon Mac** — Get the [portable preview](https://github.com/glin93/HubRelay/releases/tag/v0.2.0). Python, the official Hugging Face and ModelScope SDKs, and the local web UI are bundled. Verify the archive against the release checksums before launching. This preview is ad hoc signed and has no Apple notarization.

**From source** — Use Python 3.12 on a supported macOS or Linux host.

```sh
git clone https://github.com/glin93/HubRelay.git
cd HubRelay
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

Start with a 350,668-byte public dataset file. No account or second machine required when both hubs allow public access.

```sh
hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --out ./sample
hubrelay check Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --from-dir ./sample
```

Look for `bytes_match_both` with `--json`. To inspect a much larger model without fetching the weights, run `hubrelay inspect Qwen/Qwen4-35B-A3B --file '*.safetensors'`. [See the 33-shard metadata comparison](examples/qwen4-weights.json).

> **Choosing a command** · `pull` defaults to the model's `*.safetensors` files. For a complete snapshot including the tokenizer and config, use `hubrelay download OWNER/NAME --origin hf` or `--origin ms`. Choose a new output directory for each export.

<details>
<summary><b>Prefer a window?</b> Run <code>hubrelay ui --open</code> to see sources, progress and verification.</summary>

The UI runs locally. The current interface is in Simplified Chinese. The standalone core also supports third-party front ends.

![HubRelay local UI showing a completed DeepPlanning download and a dual-hub hash match](docs/assets/workspace.png)

</details>

## Two hosts. Three blocks. One tokenizer.

In a [real transfer](TESTED.md) of `Qwen/Qwen3-0.6B/tokenizer.json`, two HTTPS endpoints served different ranges of the **same file**.

| Source | Bytes accepted | Share |
| --- | ---: | ---: |
| `hf-mirror.com` | 4,194,304 | 36.7% |
| `huggingface.co` | 7,228,350 | 63.3% |
| **Complete file** | **11,422,654** | **100%** |

The assembled file matched the Hugging Face SHA-256 digest. Try it with endpoints you trust. The split depends on availability and response time.

```sh
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --mode mirrors \
  --mirror https://hf-mirror.com --mirror https://huggingface.co --json
```

- **Interrupt and resume.** Run the same command again. HubRelay rechecks saved 4 MiB blocks and requests missing ranges. Final verification covers the entire file.
- **Mix sources.** In default mode, configured mirrors and peers can work together. If they cannot complete a file, the selected official SDK can fetch that file afresh.
- **Keep credentials separate.** Mirror requests omit hub tokens and cookies. Mirrors can still see the requested path and your IP. No third-party mirror is configured by default.

## Turn a mirror into a seed

| What you have | What you can do |
| --- | --- |
| A compatible HTTPS mirror | Serve byte ranges without changing the server. Set a preferred source with `hubrelay mirror primary URL`. |
| A workstation with a verified copy | Run `share` to serve selected cache entries while the process is running. |
| A server with existing snapshots | Run `station` to verify and serve selected files in place. No second copy of the weights. |
| A mirror with a public domain | Publish a signed `.well-known/hubrelay.json` to introduce clients to routers. Only nodes that opt in advertise files. |

**Try a two-machine handoff.** After running the small dataset example, use the first machine's LAN address in place of the example IP. Anyone who can reach that listener can fetch the selected file unless you use `--allow`.

```sh
# Machine A · share the verified cache entry
hubrelay share Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz \
  --bind 192.168.1.20:7443 --lan

# Machine B · discover peers and require a peer copy for the file body
hubrelay peer discover
hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz \
  --mode live --lan --out ./from-lan
```

For a permanent station, edit [the example snapshot list](examples/station.json), run `hubrelay station station.json --check`, then start the station. [Operator guide](STATION.md)

**WAN discovery is experimental.** It requires explicit opt-in and a reachable bootstrap route or a known peer. There is no bundled public HubRelay router cluster. The local tests cover discovery, QUIC, TLS fallback and four-node routing. Cross-ISP NAT traversal and large-scale throughput remain unverified.

## Know what the checkmark means

| Result | Evidence |
| --- | --- |
| `metadata_only` | Compared published metadata. No local file was read. |
| `bytes_match_both` | The file matches the size and SHA-256 recorded by both hubs. |
| `bytes_match_hf` | The file matches the Hugging Face digest in mirror mode. |
| `bytes_match_witness` | The file matches a signed manifest from a peer whose key you pinned. |
| `sdk_only` | The selected official SDK handled the download. No dual-hub comparison. |

Default dual-hub transfers require matching public, ungated repositories tagged `apache-2.0`, with a matching path, size and SHA-256 for each selected file. For ordinary single-hub downloads, use `download`. For an existing file, use `check`.

In `--mode peers`, the receiver checks a pinned witness signature without calling either hub. Confirm that key independently. A hash match establishes byte equality. It cannot establish that code is safe, prove the identity behind a repository name, or grant permission to redistribute files.

## Build on the core

Run `hubrelay-core core --events` for a loopback API or add `--events` to a CLI task for newline-delimited JSON. The API's startup secret controls local jobs. Keep it out of logs. For hub credentials, use `hubrelay login hf` or `hubrelay login ms`. CLI logins use private SDK files by default. On macOS, add `--keychain` for Keychain storage.

[Core API](API.md) · [Mirror stations](STATION.md) · [Test evidence](TESTED.md) · [Release verification](RELEASE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

HubRelay is licensed under [Apache-2.0](LICENSE). Models, datasets and third-party dependencies retain their own licenses.
