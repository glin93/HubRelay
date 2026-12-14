# HubRelay 0.2.0

用仓库名下载模型和数据集，分别显示文件来源和校验依据。[Linux x86_64 / ARM64](LINUX.md) 和 macOS Apple Silicon 便携版已内置 Python、Hugging Face Hub、ModelScope Hub、iroh 和 mDNS。解压后保留 `_internal` 目录，在终端进入含可执行文件的目录运行 `./hubrelay`。

macOS 预览版没有 Apple Developer ID 签名或公证。启动前从独立可信渠道核对 ZIP 的 SHA-256，解压至新目录。不要在未核实来源的客户端中输入凭据。校验说明见 [发布验真](../RELEASE.md)。

## 首次启动

- 图形界面在便携目录运行 `./hubrelay ui --open`，或者双击随包的“启动 HubRelay.command”。这是本机浏览器界面，关闭终端会停止核心。
- 独立无界面核心运行 `./hubrelay-core core --events`，适合第三方客户端接入。仅绑定本机，启动密钥不要写入日志。参见 [核心 API](../API.md)。
- 多镜像可运行 `./hubrelay mirror add https://hf-mirror.com`，指定其他同步的镜像时可继续添加。仅在确定信任站点并同意向它请求内容时使用。参见 [镜像站和公网路由](../STATION.md)。
- macOS 可用 `./hubrelay login hf --keychain` 或 `./hubrelay login ms --keychain`。GUI 默认使用系统钥匙串，CLI 默认通过 SDK 存储。

## 两分钟试用

下面使用公开数据集的一个 350,668 字节文件。下载、导入和校验均不会运行或解压文件。

```sh
./hubrelay inspect Qwen/Qwen4-35B-A3B --file '*.safetensors'
./hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --out ./sample
./hubrelay check Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --from-dir ./sample
```

### 局域网找节点

A 上执行上述 pull 后，选择自己所在局域网的 IPv4 地址。把下面示例中的 192.168.1.20 换成 A 的实际地址。已有文件可先用 `import` 代替 `check` 导入缓存。

```sh
./hubrelay share Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --bind 192.168.1.20:7443 --lan
```

B 在同一局域网运行以下命令。网络需允许 mDNS 组播。如有多个网卡，可加 `--interface 本机IPv4`。

```sh
./hubrelay peer discover
./hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --lan --out ./from-lan
```

- `share` 只在运行期间分享选中的缓存文件及清单。Ctrl+C 停止，默认只监听本机。显式绑定局域网时，任何能连到该端口的节点默认都可以读取选中内容。可选 `--allow 客户端公钥` 限定连接方，公钥由 `peer id` 获取。
- `--lan` 使用 mDNS 广播或发现节点地址、端口、公钥和协议版本，不广播模型名。查询时对端能看到请求的摘要。分享端和下载端都需要开启，默认不开启。
- 客户端对发现的节点按文件摘要询问可用性。最多同时配置 16 个直接节点。默认并行处理 3 个文件，`--jobs` 可调。节点按 4 MiB 块协同传输，优先 QUIC，失败后尝试 TLS 1.3/TCP，也可指定 `--transport tls`。不是 Hysteria 或 AnyTLS 客户端。
- 续传会重算已写分块的本地摘要，最终检查完整文件 SHA-256。块摘要用于检测本地损坏，不能提前证明分块来自官方。节点给出错误数据时可能需要重取整文件。官方补齐按文件进行，不能继承 P2P 半个文件。缓存和导出通常各占一份空间，`--cache-only` 可跳过导出。
- 公网接入需要显式使用 --wan，可使用镜像站公布的引导记录或 --bootstrap。默认不向公网宣告。没有预置运营中的 HubRelay 路由集群。

### 纯节点下载与见证

先从可信渠道核对分享端打印的完整公钥。只需添加一次节点。不要把陌生节点自己发布的公钥当作官方身份。

```sh
./hubrelay peer add 'iroh://节点公钥@192.168.1.20:7443'
./hubrelay pull Qwen/DeepPlanning --kind dataset --file database_level3.tar.gz --mode peers --out ./from-peer
```

`--mode peers` 只向指定或已保存的节点查询签名清单，接收端不调用平台 API。清单签名覆盖仓库类型、ID、版本、时间和文件摘要。可加 `--revision` 固定期望 HF commit。自动发现只能为已固定的公钥补充地址。签名证明文件与该节点的声明一致，不证明平台账号授权、发布者身份或文件安全。清单是节点分享时的快照，不保证最新。独立的 `witness keygen / attest / verify` 支持手动签发和离线验证已有文件，详见 `./hubrelay witness --help`。

### 官方下载与可选登录

```sh
./hubrelay login hf
./hubrelay login ms
./hubrelay status --online
./hubrelay download Qwen/Qwen3-0.6B --origin ms --file config.json --out ./config
./hubrelay logout hf
```

推荐只读令牌。登录使用隐藏输入和官方 SDK，在 `~/.config/hubrelay` 独立保存凭据，目录和文件分别限制为当前用户可读写的 0700 和 0600。未使用 --keychain 时，这些凭据文件不通过系统钥匙串加密。退出仅清除此工具保存的对应平台登录，不会清除其他工具的登录或撤销平台令牌。环境变量 HF_TOKEN 和 MODELSCOPE_API_TOKEN 可以覆盖保存值。不要把凭据传到节点或写入命令行参数。可通过 HUBRELAY_HOME 指定单独配置目录。对象默认存入 `~/.cache/hubrelay/objects`。

| 用途 | 命令 | 对齐依据 |
|---|---|---|
| 只查摘要 | inspect | 平台元数据或节点清单 |
| 校验本地副本 | check --from-dir DIR | 本地实际字节 |
| 节点优先，官方补齐 | pull --lan --origin hf 或 ms | 官方双源摘要 |
| 只从节点获取正文 | pull --mode live --lan | 官方双源摘要 |
| 只连接已指定节点 | pull --mode peers | 节点签名 |
| 官方 SDK 获取完整仓库或指定文件 | download --origin hf 或 ms | 官方 SDK，不标记双源一致 |

`pull` 默认选模型的 *.safetensors 权重，不包括推理配置、代码和 tokenizer。数据集需指定 --file。要下载完整可用的官方快照，使用 download 并省略 --file。若只有 HF 记录，可使用 pull --mode mirrors 配合配置的镜像，要求公开仓库和 HF LFS SHA-256。双源流程要求两边同名公开仓库、非 gated、许可标签均为 apache-2.0，且所选文件路径、大小、SHA-256 全部一致。两个仓库的 commit 各自记录，魔搭数据集未返回 commit 时显示 master。标签不等于分发许可，分享前请确认发布方和适用条件，保留许可与署名。官方查询失败不会自动降级到个人见证。

## UI 调用

本地进程接口无需另开 HTTP 端口。一次调用对应一个任务。用 --json 取结果，用 --events 消费 stdout 每行一个 JSON 对象，stderr 留作诊断。不要用 shell 拼接用户输入。登录时使用 login hf --stdin --events，通过匿名管道写入一行 Token，关闭写端。不得把 Token 写入日志。

事件格式为 v=1、seq、event、elapsed_ms 和具体字段。常见事件包括 start、discovery、plan、source、resume、progress、retry、file、export、listening、result 和 error。P2P progress 表示本次文件尝试的进度，只有 file 表示整文件验真完成。官方 SDK 走文件级进度。退出码 0 表示完成，非零时不要展示成功。下载的最终 result.data 包含 files、source_bytes 和 alignment，来源字节统计为最终采用的内容，不计丢弃副本及网络协议开销。

| alignment | 建议界面文案 |
|---|---|
| metadata_only | 已对比官方摘要，未读文件 |
| witness_metadata | 见证签名有效，未读文件 |
| bytes_match_hf | 所选文件与 HF 摘要一致 |
| bytes_match_both | 所选文件与双源摘要一致 |
| bytes_match_witness | 所选文件与见证清单一致 |
| sdk_only | 已由官方 SDK 下载，未做双源校验 |

## 源码运行和测试

推荐 Python 3.12。macOS ARM64、Linux x86_64 / ARM64 需匹配 iroh 支持的平台。已验证 Apple Silicon Mac 以及两种架构的 Ubuntu 22.04 原生构建。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
hubrelay --help
python -m unittest -v
HUBRELAY_TEST_NETWORK=1 python -m unittest -v
python -m pip install pyinstaller==6.22.3
./build.sh directory
./build.sh
```

便携版目录是 dist/0.2.0/portable/hubrelay，单文件程序是 dist/0.2.0/hubrelay，执行 ./build.sh core 构建无图形界面的独立核心。单文件每次启动都要解包，建议日常使用便携版。
