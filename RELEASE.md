# 客户端发布与独立验真

0.2.0 是预览构建。macOS 二进制为 ad hoc 签名，未做 Apple Developer ID 签名和公证。先用系统自带的 shasum 和独立渠道给出的 SHA-256 校验 ZIP。不要依赖待验证的程序给自己背书。仓库测试中的 3/5 密钥组仅验证多签流程，不能代表正式维护者。本次 GitHub 预览版提供 SHA256SUMS，未发布生产签名根。

## 多方发布

release 命令也可通过独立的 python3 relay_release.py 运行，需安装 cryptography 和 filelock。各维护者分别本地执行 keygen，保留自己的加密私钥，交换公钥。实际发布应由不同人员保管，不能把全部密钥放在构建机。

```sh
hubrelay release keygen maintainer.pem
hubrelay release root --threshold 3 --out root.json "$A" "$B" "$C" "$D" "$E"
```

通过独立渠道确认 root 返回的 pin。下列命令在同一目录运行，第一版允许 log.json 尚不存在。已有版本必须传入完整历史。各维护者按同一顺序核对每个文件后独立签署，汇总至少三个不同的签名。

```sh
hubrelay release prepare --policy root.json --pin "$PIN" --log log.json --version 0.2.0 --days 30 --out release.json app.zip
hubrelay release sign --policy root.json --pin "$PIN" --log log.json --key maintainer.pem --manifest release.json --out a.sig app.zip
hubrelay release append --policy root.json --pin "$PIN" --log log.json --manifest release.json --checkpoint tip.json a.sig b.sig c.sig
python3 relay_release.py verify --policy root.json --pin "$PIN" --log log.json --state "$HOME/.config/hubrelay/last-tip.json" app.zip
```

检查版本严格递增、前序摘要、Merkle 根、签名阈值、元数据有效期和目标文件。状态路径保存在可信的私有目录，防止替换历史或回滚。第一次安装需独立核实最新版本与根指纹。日志本身可复制到多个镜像，不会自动发布。没有实现完整 TUF 的根轮换、自动升级或日志分叉监控。维护者应交叉核验检查点。

## 可选 Bitcoin 时间戳

发布人员另行安装 opentimestamps-client，确保可信的 ots 在 PATH 中。使用已验证的日志重算检查点并确认与 tip.json 一致，再选择是否向外提交。以下 stamp 和 upgrade 会访问外部服务。普通下载无需这些步骤。

```sh
hubrelay release anchor stamp tip.json --submit
hubrelay release anchor upgrade tip.json --submit
hubrelay release anchor verify tip.json
```

stamp 生成待确认的 tip.json.ots。upgrade 等待日历提供证明。verify 需要可用的 Bitcoin 验证环境。仅凭接受回执不能声称已经上链。链上承诺不认证维护者身份，也不证明模型安全。本次没有向公网提交。
