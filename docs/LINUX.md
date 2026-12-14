# HubRelay on Linux · Linux 使用说明

[Download v0.2.0](https://github.com/glin93/HubRelay/releases/tag/v0.2.0) · [Build logs](https://github.com/glin93/HubRelay/actions/runs/49256818416)

Use `uname -m` to select `x86_64` (Intel or AMD) or `aarch64` (ARM64). The native packages target glibc Linux, built and tested on Ubuntu 22.04 with glibc 2.35. No CUDA, GPU or system Python is required. Alpine/musl, older glibc and 32-bit systems have not been validated.

## Desktop · 便携版

```sh
arch=$(uname -m)
base=https://github.com/glin93/HubRelay/releases/download/v0.2.0
pkg=HubRelay-0.2.0-linux-$arch
curl -fLO "$base/$pkg.tar.gz" && curl -fLO "$base/SHA256SUMS-linux" &&
  grep -F "  $pkg.tar.gz" SHA256SUMS-linux | sha256sum -c - &&
  tar -xzf "$pkg.tar.gz" && "./$pkg/hubrelay" --version
```

Keep the entire extracted folder together. To launch the local browser UI run the following command.

```sh
"./$pkg/hubrelay" ui --open
```

## Headless · 服务器与 GPU 集群

```sh
arch=$(uname -m)
base=https://github.com/glin93/HubRelay/releases/download/v0.2.0
pkg=HubRelay-Core-0.2.0-linux-$arch
curl -fLO "$base/$pkg.tar.gz" && curl -fLO "$base/SHA256SUMS-linux" &&
  grep -F "  $pkg.tar.gz" SHA256SUMS-linux | sha256sum -c - &&
  tar -xzf "$pkg.tar.gz" && "./$pkg/hubrelay-core" status
```

Run `"./$pkg/hubrelay-core" core --events` to start the local API. Its startup secret controls local jobs. Avoid logging it. The Core package also accepts normal CLI commands. Single-file executables unpack at startup. On clusters where /tmp is mounted noexec, use the portable directory build or set TMPDIR to a private, executable scratch directory.

### Remote UI · 在本机浏览器访问远程 Linux 服务器

Use the **portable** package on the remote host. Keep the listener private. In the server terminal, run `./hubrelay ui --port 17443` from the extracted directory. On your local machine, forward the same loopback port with SSH.

```sh
ssh -N -L 127.0.0.1:17443:127.0.0.1:17443 user@your-server
```

Open the full local URL printed by the server in your own browser. Keep the fragment private. The interface is currently in Simplified Chinese.

### 快速检查

在解压后的便携版目录运行以下命令。服务器版把 `./hubrelay` 换成 `./hubrelay-core`。无需 GPU。Linux 版使用独立的 SDK 凭据目录，macOS 的 --keychain 不适用。

```sh
./hubrelay status
./hubrelay download Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --out sample
./hubrelay check Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --from-dir sample --json
```

预期看到 `bytes_match_both`。请使用新目录，并保留便携版中的 `_internal`。远程服务器可通过上面的 SSH 端口转发访问界面。不要把本地控制 API 暴露到公网。分享文件前请确认许可及所在运行环境的使用规则。

## Rebuild

Use a fresh Python 3.12 environment on the target CPU. Install requirements.txt and PyInstaller 6.22.3, run `./build.sh directory`, then `./build.sh core` and `python scripts/linux_bundle.py --arch "$(uname -m)"`. The [Linux workflow](../.github/workflows/linux.yml) runs the loopback transport suite before packaging, then verifies extracted archives without the build environment.
