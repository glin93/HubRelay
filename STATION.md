# 把镜像站接入 HubRelay

镜像站可以只提供 HTTPS 分块，也可以增加常驻节点和路由入口。三个角色可以由同一台服务器承担。个人用户默认只下载，主动执行 share 才提供文件。

## 1. 不改造现有镜像

站点需兼容 HF 的 /仓库/resolve/提交号/文件 路径，数据集路径多一层 /datasets。每次 Range 请求须返回正确的 206、Content-Range 和总长度。默认不配置第三方站点。将以下示例替换成自有镜像或已确认的公共源。

```sh
hubrelay mirror add https://a.example.org https://b.example.org
hubrelay mirror primary https://b.example.org
hubrelay mirror list
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --mode mirrors
```

主镜像排在第一位，分配第一个待取块。其余站点和在线节点动态领取剩余分块，快的来源可以领取更多。没有保底流量配额。一个文件只有一块时通常只需一个来源。支持 --mirror 多次覆盖本次配置、--no-mirrors 关闭镜像、mirror remove 删除。--mode mirrors 从 HF 取公开元数据，正文只用镜像，默认 auto 会尝试节点、镜像和官方 SDK。指定源的认证和 Cookie 不传给镜像。镜像会看到访问的路径、客户端 IP 和 Range。

## 2. 复用站内文件，不额外复制

先对照 examples/station.json 指定已有的绝对路径与文件选择范围。一个进程在一个端口提供多个仓库。路径应是不可变快照，不能通过软链接跳到目录外。启动时读取 HF 和魔搭的公开元数据、复算所选文件的 SHA-256，任一个冲突就拒绝启动。相同内容按摘要去重。启动后不得修改文件，更新时切换快照并重启。不会扫描或开放目录内的其他文件。

```sh
hubrelay station station.json --check
hubrelay station station.json --bind 192.168.1.20:7443 --lan
```

默认只监听回环。显式开启公网或绑定其他 IP 会向可连接的对端提供选中的内容，须自行确认再分发条件。公网模式和局域网模式分开启动。客户端使用 peer discover 或 pull --lan 发现局域网中的站点。

## 3. 让镜像站介绍其他分享者

站方在固定 HUBRELAY_HOME 下运行以下命令，私钥 node.key 只能保存在服务账号私有目录。使用已有域名的可靠 HTTPS 服务，单独托管生成的 JSON 文件。不要把配置目录暴露在 Web 根目录中。

```sh
hubrelay mirror bootstrap https://mirror.example.org --out hubrelay.json
hubrelay station station.json --wan --router
```

将 hubrelay.json 放到 https://mirror.example.org/.well-known/hubrelay.json 。它只有站点地址、节点公钥、签发时间、到期时间和签名。30 天内重新生成并替换。可以重复 --router 公钥 为该文件增加其他独立入口。还可给 station 增加 --bootstrap 另一台路由节点公钥，或单独运行 hubrelay router --wan。各实例使用不同的私钥。

用户侧操作如下。

```sh
hubrelay mirror add https://mirror.example.org
hubrelay mirror discover
hubrelay pull Qwen/Qwen3-0.6B --file tokenizer.json --wan
hubrelay share Qwen/Qwen3-0.6B --file tokenizer.json --wan
```

最后一行只在用户决定分享时执行。--wan 会使用 iroh n0 的公网发现、打洞和中继。域名的 HTTPS 证书确立初次引导关系，节点签名绑定站点和地址表。发现的节点不被自动添加为可信见证人。无此文件的镜像继续作为 HTTPS 源。仅有 HTTP 服务的站点不会自行识别或登记下载者。

- 公网发现用仓库类型与 ID 的哈希查找候选者，随后按文件 SHA-256 询问是否有具体内容。哈希可被猜测，不能当作匿名保障。
- 自定义路由协议采用 XOR 距离，每批询问最多三个节点、最多五轮。提供者记录由本人签名且只能通过本人连接提交，15 分钟过期，正常约 5 分钟续期。路由只转发节点 ID。它是小型网络用的实验性实现，不兼容 Bitcoin 或 BitTorrent DHT。
- 公网节点能看到通信对端及部分元数据。首次使用仍要有可达的入口。不存在内置的 HubRelay 公共路由集群，n0 服务也不代管仓库索引。可手动提供 --bootstrap 或环境变量 HUBRELAY_BOOTSTRAP。
- 多个路由节点提高可用性，不能保证抵抗恶意节点占据路由表、断网或所有副本同时离线。生产使用前应验证运营商链路、限流、资源消耗和站点条款。
