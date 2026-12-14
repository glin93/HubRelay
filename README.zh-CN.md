![HubRelay · 多源下载，逐文件验真。官方仓库提供摘要，镜像和节点贡献分块，客户端核对完整文件的 SHA-256。](docs/assets/architecture.zh-CN.svg)

<p align="center">
  <a href="README.md"><b>English</b></a> &nbsp; · &nbsp;
  <a href="https://github.com/glin93/HubRelay/releases/tag/v0.2.0">下载预览版</a> &nbsp; · &nbsp;
  <a href="docs/GUIDE.zh-CN.md">完整指南</a> &nbsp; · &nbsp;
  <a href="STATION.md">镜像站接入</a> &nbsp; · &nbsp;
  <a href="API.md">Core API</a> &nbsp; · &nbsp;
  <a href="LICENSE">Apache 2.0</a>
</p>

**实验室刚下完 100 GB 权重，第二台机器还要再占一次公网带宽吗？**

给 HubRelay 一个仓库名，它就能从附近的电脑、HTTPS 镜像站和官方仓库获取模型或数据集。下载后你能看到两件事，**文件是谁传来的，内容和谁的记录一致**。不用找种子文件，也不用自己制种。

```sh
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --lan
```

**已经在运营镜像站？磁盘上的文件可以直接做种。** 一个常驻进程能服务多个仓库，还可以帮助新用户找到其他正在分享的节点。普通用户下载后默认不会上传。

## 一分钟试用

| Linux 架构 | 便携版 | 服务器版 |
|---|---|---|
| x86_64 · Intel / AMD | [命令行 + 界面](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-0.2.0-linux-x86_64.tar.gz) | [Core](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-Core-0.2.0-linux-x86_64.tar.gz) |
| aarch64 · ARM64 | [命令行 + 界面](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-0.2.0-linux-aarch64.tar.gz) | [Core](https://github.com/glin93/HubRelay/releases/download/v0.2.0/HubRelay-Core-0.2.0-linux-aarch64.tar.gz) |

**Linux** · 两种架构均在原生 Ubuntu 22.04、glibc 2.35 上实测。程序已内置 Python 和官方 SDK。在空目录里执行以下命令，自动选择当前 CPU 架构并校验便携版。

```sh
arch=$(uname -m)
base=https://github.com/glin93/HubRelay/releases/download/v0.2.0
pkg=HubRelay-0.2.0-linux-$arch
curl -fLO "$base/$pkg.tar.gz" && curl -fLO "$base/SHA256SUMS-linux" &&
  grep -F "  $pkg.tar.gz" SHA256SUMS-linux | sha256sum -c - &&
  tar -xzf "$pkg.tar.gz" && "./$pkg/hubrelay" --version
```

桌面用户执行 `"./$pkg/hubrelay" ui --open`。服务器可直接下载 Core，解压后在目录中执行 `./hubrelay-core core --events`。[Linux 安装、SSH 访问与兼容性](docs/LINUX.md)。

**Apple Silicon Mac** 用户可下载 [图形界面便携版](https://github.com/glin93/HubRelay/releases/tag/v0.2.0)。包内含 Python、HF 和魔搭官方 SDK。对照发布页的 SHA-256 验证 ZIP 后，解压并保留 `_internal`，运行 `./hubrelay ui --open`。当前为 ad hoc 签名的预览构建，未经 Apple 公证。

**从源码安装**，推荐使用 Python 3.12。

```sh
git clone https://github.com/glin93/HubRelay.git
cd HubRelay
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

用 350,668 字节的公开数据集文件试跑一次。两个平台均开放访问时，无需账号，也不用准备第二台机器。

```sh
hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --out ./sample
hubrelay check Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --from-dir ./sample
```

想看看大模型有多大，可以运行 `hubrelay inspect Qwen/Qwen4-35B-A3B --file '*.safetensors'`。这一步只读元数据。[查看 33 个权重分片的双源对比记录](examples/qwen4-weights.json)。

> `pull` 对模型默认只选择权重。需要 tokenizer、配置等完整文件时，使用 `hubrelay download OWNER/NAME --origin hf` 或 `--origin ms`。每次导出请选择新的目录。

<details>
<summary><b>查看实际界面</b> · 运行 <code>hubrelay ui --open</code></summary>

![在本机完成 DeepPlanning 样例下载并与官方双源对齐](docs/assets/workspace.png)

</details>

## 同一个文件，两个站点一起传

我们用 `Qwen/Qwen3-0.6B/tokenizer.json` 跑了一次[真实下载](TESTED.md)。两个站点各自提供文件中的一部分，拼成的完整文件与 HF 发布的 SHA-256 一致。

| 来源 | 实际采用字节 | 占比 |
| --- | ---: | ---: |
| `hf-mirror.com` | 4,194,304 | 36.7% |
| `huggingface.co` | 7,228,350 | 63.3% |
| **完整文件** | **11,422,654** | **100%** |

下面的命令只为本次任务指定镜像。请使用自己信任的站点，实际分配比例随网络变化。

```sh
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --mode mirrors \
  --mirror https://hf-mirror.com --mirror https://huggingface.co --json
```

- **断点续传**。重新执行原命令，客户端复核已保存的 4 MiB 分块，只请求缺失的部分，最后校验整个文件。
- **多源互补**。默认模式下，镜像和 P2P 节点可以同时供块。仍然缺少的文件由官方 SDK 整文件重新获取。
- **凭据隔离**。镜像请求不携带平台 Token 或 Cookie。镜像仍能看到请求路径和 IP。默认没有配置第三方镜像。

## 让镜像站成为网络的一部分

| 现有资源 | 接入方式 |
| --- | --- |
| 支持 Range 的 HF 兼容镜像 | 客户端用 `hubrelay mirror primary URL` 指定主镜像，服务器无需改造 |
| 已下载文件的电脑或 NAS | 运行 `share`，按需分享已校验的缓存 |
| 已同步快照的镜像站 | 运行 `station` 原地校验并做种，不需要再复制一份权重 |
| 有公网域名的站点 | 通过签名的 `.well-known/hubrelay.json` 介绍路由入口，帮助发现主动分享的节点 |

**两台机器接力**。先在 A 上跑完前面的小文件示例，将下面的 IP 换成 A 的实际局域网地址。未设置 `--allow` 时，能够连到监听端口的节点均可以获取选中的文件。

```sh
# A 分享已校验的文件
hubrelay share Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz \
  --bind 192.168.1.20:7443 --lan

# B 从官方查询摘要，只从节点获取文件正文
hubrelay peer discover
hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz \
  --mode live --lan --out ./from-lan
```

镜像站可以从 [station.json](examples/station.json) 开始，按实际目录修改后执行 `hubrelay station station.json --check`。[查看站点部署步骤](STATION.md)。

公网发现仍处于实验阶段，显式开启后还需要可用的引导入口或已知节点。当前没有预置运营中的公共路由集群。已在本地验证发现、QUIC、TLS 续传和四节点路由，尚未验证跨运营商 NAT 和大规模吞吐量。

## 看懂“验证通过”

| 结果 | 实际依据 |
| --- | --- |
| `metadata_only` | 只比较平台元数据，未读取本地文件 |
| `bytes_match_both` | 本地文件大小及 SHA-256 与 HF、魔搭记录均一致 |
| `bytes_match_hf` | 镜像下载的文件与 HF 摘要一致 |
| `bytes_match_witness` | 与用户事先核对公钥的见证节点所签清单一致 |
| `sdk_only` | 官方 SDK 下载完成，未做双源校验 |

默认双源流程要求两个平台存在同名、公开、非 gated 且标注为 `apache-2.0` 的仓库。每个选中文件的路径、大小和 SHA-256 都要一致。常规单源下载用 `download`，已有副本用 `check`。

纯节点模式 `--mode peers` 不调用两个平台的 API，接收方须通过独立渠道确认见证人的公钥。摘要一致只能证明字节相同，无法证明代码安全、账号身份或再分发权限。

## 为你自己的客户端提供核心

运行 `hubrelay-core core --events` 启动本机 API，或给 CLI 任务加 `--events` 获取逐行 JSON。启动密钥能够控制本地任务，切勿写入日志。用 `hubrelay login hf` 和 `hubrelay login ms` 可选登录。CLI 默认将凭据保存在 SDK 私有目录，macOS 可加 `--keychain`。

[完整指南](docs/GUIDE.zh-CN.md) · [核心 API](API.md) · [站点部署](STATION.md) · [测试记录](TESTED.md) · [发行验真](RELEASE.md) · [参与开发](CONTRIBUTING.md) · [安全说明](SECURITY.md)

HubRelay 源码采用 [Apache-2.0](LICENSE) 许可证。模型、数据集和第三方组件各自适用原有许可证。
