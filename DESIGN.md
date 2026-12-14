# 信任、发现和公网演进

## 现有实现

局域网用 DNS-SD/mDNS 找到候选节点，然后通过指定公钥建立 QUIC 或 TLS 连接，按 SHA-256 查询对象是否存在。没有专用种子服务器。接收端把陌生节点当作可选传输源，只有经过本地配置的见证公钥才能用于纯节点验真。两平台摘要相同表明仓库文件一致，用户仍需核对 owner 和所需版本。

当前版本的安装包校验、发布签名与有效期说明见 [发布验真](RELEASE.md)。

## 公网设计与实现边界

0.2.0 实现签名提供者记录、XOR 迭代查找、HTTPS 镜像引导、iroh 公网模式和多方发布验真。以下为更长期的演进设计。没有自行实现 Bitcoin、完整 TUF 或 libp2p 兼容协议。实际用法见 [镜像站](STATION.md) 与 [发布说明](RELEASE.md)。

1. 新客户端从本地缓存、多个独立 DNS 引导地址或手动联系人建立第一批连接。接下来借鉴 Bitcoin 的 addr 消息交换短时节点记录。独立校验节点签名、序号和有效期，限制单个来源可推荐的数量，拒绝陌生节点推荐的内网地址。引导节点无需存模型。
2. 在 Kademlia DHT 中按摘要查找在线提供者。先从官方元数据或可信签名清单确定版本，再定位分片。提供者记录短时续租，离线后过期。不要把 IP、账户、Token、下载记录或模型请求永久写入公共账本。公开查询的摘要也可能暴露模型偏好。
3. 发现地址后还需解决可达性。优先直连，其次尝试 NAT 打洞，仍失败时可使用明确选择的中继或官方源。节点发现本身不提供带宽。所有副本都离线且官方源不可用时无法下载。
4. 模型签名与客户端发布签名使用独立的密钥和信任根。客户端发布清单绑定版本、平台和包摘要。正式版可用 TUF 阈值签名及有效期抵御单密钥失陷、降级和冻结，通过透明日志公开发布历史。若需要区块链审计，可定期提交 Merkle 根。它只能佐证历史承诺，无法让已经被替换的验证器恢复可信。

## 参考资料

[Bitcoin 节点发现](https://developer.bitcoin.org/devguide/p2p_network.html#peer-discovery) · [Kademlia 提供者路由](https://libp2p.io/docs/kademlia-dht/) · [穿越 NAT](https://docs.libp2p.io/concepts/hole-punching) · [TUF](https://theupdateframework.io/docs/faq/) · [Sigstore Rekor](https://docs.sigstore.dev/logging/cli/) · [Apple 公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
